"""CLI entry point (SPEC §9). Orchestrates resolve -> probe -> transcript -> frames -> merge.

Build state: spine (resolve, subtitle probe, bundle write) is live. Whisper/frames/vision call
their stage modules, which fail loud until their build step lands.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .cache import fs_key, load_json, save_json
from .config import Settings
from .danmaku import represent_danmaku
from .merge import build_bundle, write_bundle
from .parts import run_parts, select_parts
from .player_api import ViewError
from .probe import probe
from .providers.base import Canonical, select_provider
from .schema import SCHEMA_VERSION, Frame, Segment, Transcript
from .transcribe import (
    ASRPreflightError,
    download_audio,
    require_whisper_runtime,
    transcribe,
    whisper_model_path,
)

# NOTE: `probe` here is the metadata pre-flight probe (probe.py), used by the `probe` CLI verb
# and overridable as `cli.probe` in tests. Platform-specific subtitle acquisition + the quality
# gate now live entirely inside each Provider (see blisolver/providers/); this module only asks
# the URL-selected provider for a SubtitleOutcome (decide_transcript below).


def _log(message: str) -> None:
    """Progress goes to stderr, always.

    stdout is a machine-readable channel: `probe` puts one JSON object there, and `ingest --json`
    does the same. Mixing progress text into stdout is what forced every caller to guess where a
    bundle landed by reconstructing the output directory name — a guess that silently broke when
    the delivery directory gained a title prefix.
    """
    print(message, file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Split out from `parse_args` so tests can introspect the real flag set instead of restating it.
    `tests/test_skill_docs.py` walks this parser to assert the skill documents every flag the
    application accepts, which is how an undocumented new flag becomes a test failure rather than
    something a reader has to notice.
    """
    p = argparse.ArgumentParser(prog="blisolver", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="run the full ingest pipeline for a video/part")
    ingest.add_argument("url")
    ingest.add_argument(
        "--part", type=int, default=None, help="1-based part index (default: from URL)"
    )
    ingest.add_argument("--all-parts", action="store_true", help="loop every part (D12)")
    ingest.add_argument(
        "--force-whisper", action="store_true", help="skip subtitle, always Whisper"
    )
    ingest.add_argument(
        "--robust", action="store_true", help="disable condition_on_previous_text"
    )
    ingest.add_argument("--no-vision", action="store_true", help="skip frame captioning")
    ingest.add_argument(
        "--dedup-threshold", type=int, default=None,
        help="phash hamming distance to collapse near-duplicate frames (default: 10)",
    )
    ingest.add_argument(
        "--scene-threshold", type=float, default=None,
        help="DEPRECATED, ignored (D13 replaced scene-cut detection); use --dedup-threshold",
    )
    ingest.add_argument("--out", default=None, help="output root (default: ./out)")
    ingest.add_argument(
        "--no-frame-images", action="store_true", help="omit PNGs from out/ (D8)"
    )
    ingest.add_argument(
        "--lang", default=None,
        help="pin transcription language (default: zh for bilibili, auto-detect for YouTube)",
    )
    ingest.add_argument(
        "--danmaku", action="store_true",
        help="opt-in: fetch + mirror the bilibili danmaku (audience comment) track (bilibili only)",
    )
    ingest.add_argument(
        "--interactions", action="store_true",
        help="opt-in: fetch bilibili command-danmaku aggregates — 投票 votes + 评分 grades "
             "(bilibili only; independent of --danmaku)",
    )
    ingest.add_argument(
        "--ocr", action="store_true",
        help="opt-in: detect + OCR burned-in (hard) subtitles into an independent `ocr` track "
             "(Phase C; runs an isolated OCR worker — requires .ocr-venv). Auto: only runs when fewer "
             "hardsubs are detected than a soft-subtitle track left unset or rejected.",
    )
    ingest.add_argument(
        "--force-ocr", action="store_true",
        help="with --ocr: skip the hard-sub pre-detection and always run dense-sample OCR "
             "(use when detection misses a hard-sub track you know is present)",
    )
    ingest.add_argument(
        "--json", action="store_true", dest="as_json",
        help="emit one JSON object on stdout with each part's bundle paths and counts "
             "(progress output always goes to stderr, so stdout stays parseable)",
    )

    probe_cmd = sub.add_parser("probe", help="cheap pre-flight metadata probe, no media")
    probe_cmd.add_argument("url")

    doctor_cmd = sub.add_parser(
        "doctor", help="offline preflight: report what will run and what will fail, no network"
    )
    doctor_cmd.add_argument(
        "--json", action="store_true", dest="as_json", help="emit one JSON object on stdout"
    )

    sub.add_parser("mcp", help="run the MCP server over stdio (Phase E Agent interface)")

    live_cmd = sub.add_parser(
        "live",
        help="monitor and acquire live stream interactions (danmaku, gifts, superchat, guards)",
    )
    live_cmd.add_argument("room_id", help="live room ID or live URL (e.g. 21452505 or https://live.bilibili.com/21452505)")
    live_cmd.add_argument("--probe", action="store_true", help="check room status without capturing")
    live_cmd.add_argument(
        "--wait", action="store_true", help="wait until stream goes live if currently offline"
    )
    live_cmd.add_argument(
        "--duration", type=float, default=None, help="maximum capture duration in seconds"
    )
    live_cmd.add_argument(
        "--wait-timeout", type=float, default=None, help="maximum time to wait for live, in seconds"
    )
    live_cmd.add_argument(
        "--out", default=None, help="session directory (default: configured out directory + unique live session name)"
    )
    live_cmd.add_argument(
        "--sessdata", default=None, help="Bilibili SESSDATA cookie value (or set BLISOLVER_SESSDATA env var)"
    )
    live_cmd.add_argument(
        "--json", action="store_true", dest="as_json",
        help="emit one JSON object on stdout with session summary and bundle paths",
    )

    from .songcut.cli import add_parser as add_songcut_parser
    add_songcut_parser(sub)

    return p


def parse_args(argv=None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def apply_overrides(settings: Settings, args) -> list[str]:
    """Apply CLI levers onto Settings; return human-readable warnings for the caller to print."""
    warnings: list[str] = []
    if args.out:
        settings.out_dir = Path(args.out)
    if args.dedup_threshold is not None:
        settings.phash_dedup_threshold = args.dedup_threshold
    if getattr(args, "scene_threshold", None) is not None:
        warnings.append(
            "--scene-threshold is deprecated and ignored (D13 replaced scene-cut detection "
            "with periodic-sample + phash dedup); use --dedup-threshold instead."
        )
    return warnings


def decide_transcript(canonical, meta, settings, args):
    # The only place a platform name remains: choosing the Whisper-fallback default language.
    # This is a default, not a control-flow branch — acquisition is fully delegated below.
    default_lang = args.lang if args.lang else (
        "zh" if canonical.platform == "bilibili.com" else None
    )
    if args.force_whisper:
        return _whisper(canonical, settings, args,
                        reason="forced via --force-whisper", lang=default_lang)

    provider = select_provider(canonical.url)
    # `--lang` reaches subtitle track selection only where a provider honours `pinned_lang`.
    # bilibili fixes its own candidate order, so there the flag affects nothing unless the run
    # falls through to Whisper. Say so rather than accepting the flag and quietly dropping it.
    if args.lang and canonical.platform == "bilibili.com":
        _log(
            f"[{canonical.id} p{canonical.part}] note: --lang {args.lang} does not choose a "
            f"bilibili subtitle track (candidate order is fixed); it applies only if this run "
            f"falls back to Whisper"
        )
    outcome = provider.fetch_subtitle(canonical, settings, meta, pinned_lang=args.lang)
    if outcome is None or not outcome.accepted:
        reason = outcome.source_reason if outcome else "no usable subtitle"
        gate = outcome.quality_gate if outcome else None
        return _whisper(canonical, settings, args, reason=reason, gate=gate, lang=default_lang)
    return Transcript(
        source=outcome.source, source_reason=outcome.source_reason,
        language=outcome.language, quality_gate=outcome.quality_gate,
        segments=outcome.segments,
    )


def _whisper(canonical, settings, args, *, reason, gate=None, lang=None) -> Transcript:
    # D6 transcript cache: keyed by identity + the params that change the output.
    #
    # `lang` is part of the key because it changes the output directly — it becomes whisper-cli's
    # `-l` flag. Omitting it meant a re-run with a different --lang returned the previous
    # language's transcript from cache, silently, with no indication that the flag had been
    # ignored.
    model = whisper_model_path()
    key = fs_key(
        canonical.platform, canonical.id, canonical.part,
        stage="transcript", force_whisper=args.force_whisper,
        robust=args.robust, model=model, lang=lang or "auto",
    )
    cached = load_json(settings.cache_dir, "transcript", key)
    if cached is not None:
        segments = [Segment(**s) for s in cached]
        # Provenance backfill (schema 1.1): old caches lack `source`; tag whisper so fuse/downstream
        # see the provenance even on a pre-1.1 cache hit. New caches already carry it.
        for seg in segments:
            if seg.source is None:
                seg.source = "whisper"
        _log(
            f"[{canonical.id} p{canonical.part}] whisper "
            f"({len(segments)} seg, cached): {reason}"
        )
    else:
        require_whisper_runtime(model)
        _log(f"[{canonical.id} p{canonical.part}] whisper: {reason} -> downloading audio...")
        audio = download_audio(canonical, settings)
        _log(f"[{canonical.id} p{canonical.part}] transcribing {audio.name} ({model})...")
        segments = transcribe(audio, robust=args.robust, model=model, lang=lang)
        save_json(settings.cache_dir, "transcript", key, [s.model_dump() for s in segments])
    return Transcript(
        source="whisper",
        source_reason=reason,
        language=lang,
        model=model,
        robust=args.robust,
        quality_gate=gate,
        segments=segments,
    )


def process_part(canonical: Canonical, settings: Settings, args) -> dict:
    """Run the pipeline for one atomic {platform, id, part} and return where its artifacts landed.

    Returning the paths is the fix for a whole class of breakage. `write_bundle` names the delivery
    directory after the sanitized video title, so no caller can derive it from the identity triple;
    every consumer that tried (the MCP job store, the skill's documented `out/<id>-p<part>` path)
    was reading a directory that stopped existing. The producer now reports the location it chose.
    """
    if args.force_whisper:
        require_whisper_runtime()
    provider = select_provider(canonical.url)
    meta = provider.fetch_metadata(canonical, settings)
    transcript = decide_transcript(canonical, meta, settings, args)

    frames = []
    frame_sources = {}
    vision_model = None
    if not args.no_vision:
        from .frames import download_video, extract_frames

        _log(f"[{canonical.id} p{canonical.part}] preparing video + frames...")
        video = download_video(canonical, settings)
        frames, frame_sources = extract_frames(canonical, video, settings)
        _log(f"[{canonical.id} p{canonical.part}] {len(frames)} frames after dedup")
        if frames:
            frames = _caption(canonical, frames, frame_sources, settings)
            vision_model = settings.lmstudio_vision_model

    danmaku = None
    if args.danmaku:
        if not hasattr(provider, "fetch_danmaku"):
            _log(f"[{canonical.id} p{canonical.part}] --danmaku ignored: "
                  f"not supported on {canonical.platform}")
        elif not settings.lmstudio_danmaku_model:
            _log(f"[{canonical.id} p{canonical.part}] --danmaku ignored: "
                  f"BLISOLVER_DANMAKU_MODEL not set")
        else:
            fetch = provider.fetch_danmaku(canonical, settings)
            # Danmaku gets its OWN fixed window cadence, decoupled from frame/transcript chunk
            # boundaries: the crowd's pace has nothing to do with slide cuts, and aligning to
            # frames would dump a static slide's minutes of danmaku into one giant window.
            danmaku = represent_danmaku(
                canonical, fetch, settings,
                duration_s=meta.duration_s, window_s=settings.danmaku_window_s,
            )

    interactions = None
    if args.interactions:
        if not hasattr(provider, "fetch_interactions"):
            _log(f"[{canonical.id} p{canonical.part}] --interactions ignored: "
                  f"not supported on {canonical.platform}")
        else:
            interactions = provider.fetch_interactions(canonical, settings)

    ocr_track = _maybe_ocr(canonical, settings, args, transcript, log=_log)

    # Phase D fusion: provenance tags are already on the segments (transcribe/provider outlets);
    # fuse annotates diagnostics (ASR hallucination + OCR cross-verification) onto the
    # transcript's source_reason. Runs automatically whenever an OCR track is present — the
    # diagnosis is downstream's authority signal (when ASR hallucinates, OCR is the corroborated
    # truth in the affected windows).
    if ocr_track is not None:
        from .fuse import fuse
        fusion = fuse(transcript, ocr_track)
        transcript = fusion.transcript
        if fusion.diagnostics:
            _log(f"[{canonical.id} p{canonical.part}] fusion: "
                 f"{'; '.join(fusion.diagnostics)}")

    bundle = build_bundle(
        canonical, meta, transcript, frames, settings,
        vision_model=vision_model, danmaku=danmaku, interactions=interactions, ocr=ocr_track,
    )
    out = write_bundle(
        bundle, settings, frame_sources=frame_sources, frame_images=not args.no_frame_images
    )
    out = Path(out)  # write_bundle returns a Path; tolerate a str from a stubbed writer
    n = len(transcript.segments)
    # Built outside the f-string: nesting the same quote character inside an f-string requires
    # Python 3.12 (PEP 701), and pyproject declares >=3.11. Written inline, this module failed to
    # parse on the declared minimum, making the whole CLI unimportable there.
    ocr_note = "no OCR" if ocr_track is None else f"ocr={len(ocr_track)} cues"
    _log(
        f"[{canonical.id} p{canonical.part}] {transcript.source}: "
        f"{n} segments, {len(frames)} frames, {ocr_note} -> {out}"
    )
    return {
        "platform": canonical.platform,
        "id": canonical.id,
        "part": canonical.part,
        "url": canonical.url,
        "title": bundle.title,
        # Absolute paths: a consumer must never have to rebuild the directory name.
        "bundle_dir": str(out),
        "bundle_json": str(out / "bundle.json"),
        "bundle_md": str(out / "bundle.md"),
        "frames_dir": str(out / "frames") if not args.no_frame_images else None,
        "transcript_source": transcript.source,
        "transcript_language": transcript.language,
        "segments": n,
        "frames": len(frames),
        "ocr_cues": None if ocr_track is None else len(ocr_track),
        "danmaku_windows": None if danmaku is None else len(danmaku.windows),
        "interactions": None if interactions is None else {
            "votes": len(interactions.votes), "grades": len(interactions.grades),
        },
    }


def _maybe_ocr(canonical, settings, args, transcript, *, log) -> list | None:
    """Phase C: detect, then OCR, the burned-in subtitle track into an independent `ocr` track.

    Skips entirely when `--ocr` is off. With `--ocr`: probes hardsubs unless `--force-ocr` is set,
    and skips dense-sample OCR when no hardsubs are detected (saves minutes on soft-sub-only
    videos). Short-circuits when the OCR isolate isn't configured (no-op + one-line diagnostic), so a
    missing ``.ocr-venv`` never breaks ingest. Requires the cached video file (frames.py downloads it
    once), so we lazily fetch it here on the rare `--ocr --no-vision` path that skipped it."""
    if not getattr(args, "ocr", False):
        return None
    if not settings.ocr_worker_path or not settings.ocr_venv_python:
        log(f"[{canonical.id} p{canonical.part}] --ocr skipped: OCR isolate not configured "
            f"(.ocr-venv or scripts/ocr_worker.py missing; Phase C setup)")
        return None

    from .detect_hardsubs import detect_hardsubs
    from .frames import download_video
    from .ocr import ocr_subtitle

    log(f"[{canonical.id} p{canonical.part}] OCR: preparing video...")
    video = download_video(canonical, settings)

    if not getattr(args, "force_ocr", False):
        verdict = detect_hardsubs(canonical, video, settings)
        log(f"[{canonical.id} p{canonical.part}] OCR: hardsub detect -> "
            f"{'present' if verdict.has_hardsubs else 'absent'} "
            f"(conf={verdict.confidence}, {verdict.positive}/{verdict.sampled}; {verdict.reason})")
        if not verdict.has_hardsubs:
            return None

    log(f"[{canonical.id} p{canonical.part}] OCR: dense-sample pass (this can take minutes)...")
    segs = ocr_subtitle(canonical, video, settings)
    log(f"[{canonical.id} p{canonical.part}] OCR: {len(segs)} burned-in cues")
    return segs or None


def _caption(canonical, frames, frame_sources, settings):
    """Step 5: D7 projector probe + per-frame captioning, all-or-nothing caption cache (D10)."""
    from .vision import PROMPT_VERSION, caption_frames, verify_projector

    frameset = hashlib.sha1("".join(f.phash for f in frames).encode()).hexdigest()[:10]
    key = fs_key(
        canonical.platform, canonical.id, canonical.part,
        stage="captions", model=settings.lmstudio_vision_model,
        prompt=PROMPT_VERSION, frameset=frameset,
    )
    cached = load_json(settings.cache_dir, "captions", key)
    if cached is not None:
        _log(f"[{canonical.id} p{canonical.part}] captions: cached ({len(cached)})")
        return [Frame(**f) for f in cached]

    verify_projector(settings)  # D7: hard-stop if the mmproj isn't really reading images
    _log(f"[{canonical.id} p{canonical.part}] captioning {len(frames)} frames via "
         f"{settings.lmstudio_vision_model}...")
    captioned = caption_frames(frames, frame_sources, settings)
    save_json(settings.cache_dir, "captions", key, [f.model_dump() for f in captioned])
    return captioned


def _run_probe(args) -> int:
    """`probe` verb: cheap pre-flight metadata, JSON on stdout only. Diagnostics/errors go to
    stderr so a caller can safely parse stdout as JSON. `probe` takes only a url (no levers),
    so `apply_overrides` doesn't apply here."""
    settings = Settings.load()
    try:
        canonical = select_provider(args.url).resolve(args.url)
        result = probe(canonical, settings)
    except (ViewError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result.model_dump()))
    return 0


def _run_ingest(args) -> int:
    settings = Settings.load()
    for w in apply_overrides(settings, args):
        _log(f"[warn] {w}")

    # Resolution may itself use the network (short URLs), before per-part work begins.
    # Forced ASR therefore needs its mandatory local dependencies even before resolve.
    if args.force_whisper:
        try:
            require_whisper_runtime()
        except ASRPreflightError as exc:
            _log(f"error: {exc}")
            return 1

    try:
        canonical = select_provider(args.url).resolve(args.url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # Enumerate parts once (cheap, no media), then run the single-part pipeline per selected
    # part with failure isolation (D12). bilibili.tv has no player-API view endpoint yet
    # (deferred), so ingest stays bilibili.com/youtube.com-only, same as probe.
    if canonical.platform == "bilibili.tv":
        print("error: ingest is bilibili.com-only; bilibili.tv unsupported (deferred)",
              file=sys.stderr)
        return 1
    provider = select_provider(canonical.url)
    total = provider.enumerate_parts(canonical, settings)

    parts = select_parts(args, canonical, total=total)
    if len(parts) > 1:
        _log(f"[{canonical.id}] {total} parts; running {len(parts)} -> {parts}")

    results = run_parts(
        canonical, parts, settings=settings, args=args, processor=process_part
    )

    failed = [r for r in results if not r.ok]
    if len(results) > 1 or failed:
        for r in results:
            status = "ok" if r.ok else f"FAILED ({r.error})"
            _log(f"[{canonical.id} p{r.part}] {status}")

    if getattr(args, "as_json", False):
        _emit_ingest_result(canonical, results)
    return 1 if failed else 0


def _emit_ingest_result(canonical: Canonical, results) -> None:
    """One JSON object on stdout describing every attempted part.

    Contract for callers (the MCP job store, the skill wrappers, Atlas):
      * `parts` always lists every attempted part, successful or not, so a partial `--all-parts`
        run is reportable rather than ambiguous.
      * a successful part carries absolute `bundle_dir`/`bundle_json`/`bundle_md`.
      * a failed part carries `error` and no paths.
    """
    print(json.dumps({
        "schema_version": SCHEMA_VERSION,
        "platform": canonical.platform,
        "id": canonical.id,
        "ok": all(r.ok for r in results),
        "parts": [
            {"part": r.part, "ok": r.ok, **({"error": r.error} if r.error else {}),
             **(r.artifacts or {})}
            for r in results
        ],
    }, ensure_ascii=False))


def _run_live(args) -> int:
    """Probe a live room or capture its interaction events into a session bundle."""
    import asyncio
    import os
    from uuid import uuid4

    from .live_runtime import (
        capture_error,
        capture_failure,
        capture_result,
        parse_room,
        probe_room,
        require_live_runtime,
        validate_capture_timing,
    )

    session = None
    sessdata = None
    try:
        room_id = parse_room(args.room_id)
        validate_capture_timing(args.wait, args.duration, args.wait_timeout)
        if args.probe and (args.wait or args.duration is not None or args.out or args.sessdata):
            raise ValueError("--probe cannot be combined with capture options")
        settings = Settings.load()
        require_live_runtime()
        if args.probe:
            result = asyncio.run(probe_room(room_id))
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                _log(f"Room {room_id}: live={result['is_live']} title={result['title']}")
            return 0

        from .live import LiveSession

        out_dir = Path(args.out).expanduser() if args.out else (
            settings.out_dir / f"live-{room_id}-{uuid4().hex}"
        )
        sessdata = args.sessdata or os.getenv("BLISOLVER_SESSDATA") or settings.sessdata
        session = LiveSession(
            room_id=room_id,
            out_dir=out_dir,
            sessdata=sessdata,
            wait_for_live=args.wait,
            max_duration_s=args.duration,
            wait_timeout_s=args.wait_timeout,
        )
        _log(f"Starting live monitoring for room {room_id} (output: {out_dir})...")
        summary = asyncio.run(session.run())
    except KeyboardInterrupt:
        message = "Live capture stopped by user"
        _log(message)
        if args.as_json:
            print(json.dumps(capture_failure(session, message, stopped=True), ensure_ascii=False))
        return 130
    except Exception as exc:  # noqa: BLE001 - the CLI reports acquisition errors as data
        message = capture_error(exc, sessdata)
        _log(f"error: {message}")
        if args.as_json:
            print(json.dumps(capture_failure(session, message), ensure_ascii=False))
        return 1

    if args.as_json:
        print(json.dumps({"status": "complete", **capture_result(session, summary)}, ensure_ascii=False))
    else:
        _log(f"Room {summary.real_room_id}: {summary.total_danmaku_count} danmaku, "
             f"¥{summary.total_monetization_cny:.2f} recorded. Bundle saved to {out_dir}")
    return 0


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # CJK titles on Windows consoles
    except Exception:
        pass

    args = parse_args(argv)
    if args.command == "songcut":
        from .songcut.cli import main as songcut_main
        return songcut_main(args)
    if args.command == "live":
        return _run_live(args)
    if args.command == "probe":
        return _run_probe(args)
    if args.command == "doctor":
        from .doctor import main as doctor_main
        return doctor_main(as_json=args.as_json)
    if args.command == "mcp":
        from .mcp import main as mcp_main
        return mcp_main()
    return _run_ingest(args)


if __name__ == "__main__":
    raise SystemExit(main())
