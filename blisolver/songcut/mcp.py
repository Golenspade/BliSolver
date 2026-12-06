"""Persisted async songcut jobs, independent of ingest/Atlas result envelopes."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from ..config import Settings
from .cli import resolve_paths
from .lyric_review import LyricCue, SongcutLyricReview
from .models import Manifest
from .state import atomic_json, identity, read_json

_PROCS: dict[str, subprocess.Popen] = {}
_LOCK = threading.Lock()
SongcutJobId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$", max_length=32)]
ReviewTime = Annotated[float, Field(ge=0, allow_inf_nan=False)]
ReviewCursor = Annotated[int, Field(ge=0)]
ReviewWindows = Annotated[list[str], Field(max_length=60)]
ReviewCues = Annotated[list[LyricCue], Field(max_length=400)]


def start(manifest: dict, settings: Settings, output: str | None = None) -> dict:
    from .pipeline import preflight
    model = Manifest.model_validate(resolve_paths(manifest, Path.cwd()))
    preflight(model, settings)
    job_id = uuid.uuid4().hex
    root = settings.cache_dir.resolve() / "songcut-jobs"
    root.mkdir(parents=True, exist_ok=True)
    manifest_file = root / f"{job_id}.manifest.json"
    atomic_json(manifest_file, model.model_dump())
    # A repeated manifest resumes the same output by default, rather than spending twice.
    logical = [{key: value for key, value in clip.model_dump().items()
                if key in {"id", "source", "part", "start", "end"}} for clip in model.clips]
    out = Path(output).expanduser().resolve() if output else (
        settings.out_dir.resolve() / "songcut" / identity(logical)[:20])
    result_path = root / f"{job_id}.result.json"
    log_path = root / f"{job_id}.log"
    record_path = root / f"{job_id}.json"
    record = {"job_id": job_id, "status": "starting", "output": str(out),
              "result_path": str(result_path), "log_path": str(log_path),
              "manifest_path": str(manifest_file), "pid": None}
    atomic_json(record_path, record)
    env = dict(os.environ)
    env["BLISOLVER_DATA_DIR"] = str(settings.data_dir.resolve())
    env["BLISOLVER_CACHE_DIR"] = str(settings.cache_dir.resolve())
    env["BLISOLVER_OUT_DIR"] = str(settings.out_dir.resolve())
    try:
        with result_path.open("w", encoding="utf-8") as result, log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen([sys.executable, "-m", "blisolver.cli", "songcut",
                                        "--manifest", str(manifest_file), "--out", str(out), "--json"],
                                       stdout=result, stderr=log, env=env,
                                       cwd=str(Path(__file__).resolve().parents[2]))
        with _LOCK:
            _PROCS[job_id] = process
        record.update(pid=process.pid, status="running")
        atomic_json(record_path, record)
    except Exception:
        atomic_json(record_path, {**record, "status": "failed"})
        raise
    return {"job_id": job_id, "status": "running", "output": str(out)}


def poll(job_id: str, settings: Settings) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise ValueError("invalid songcut job_id")
    root = (settings.cache_dir / "songcut-jobs").resolve()
    path = root / f"{job_id}.json"
    if path.resolve().parent != root:
        raise ValueError("job record is outside its store")
    record = read_json(path)
    if not record:
        return {"status": "unknown", "job_id": job_id}
    with _LOCK:
        process = _PROCS.get(job_id)
        if process and process.poll() is not None:
            _PROCS.pop(job_id, None)
    try:
        result = read_json(Path(record["result_path"]))
    except (ValueError, OSError):
        result = None
    if result:
        return {"job_id": job_id, **result}
    from ..mcp.server import _pid_alive
    if record.get("pid") and _pid_alive(record["pid"]):
        return {"status": "running", "job_id": job_id, "output": record["output"]}
    return {"status": "failed", "job_id": job_id, "output": record["output"],
            "error": "worker stopped without a result; rerun the same manifest/output to resume"}


def register(server, settings, start_budget, poll_budget, tool_result):
    from mcp.types import ToolAnnotations

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                            idempotent_hint=False, open_world_hint=True))
    def make_songcut(manifest: dict, output: str | None = None):
        """Start 制作歌切 from a songcut manifest; may download audio and call paid APIs.
        Read blisolver://guidance/references/songcut.md. Poll get_songcut(job_id).
        Draft audio/lyrics artifacts are independent of Atlas. Reuse output for recovery."""
        start_budget.check()
        return tool_result(start(manifest, settings, output))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def get_songcut(job_id: SongcutJobId):
        """Read persisted songcut status/result: running/complete/partial/failed/unknown.
        Complete means the worker finished. To deliver lyrics, inspect and recheck with
        review_songcut_lyrics. A raw lyrics file can exist with missed or invented words."""
        poll_budget.check()
        result = poll(job_id, settings)
        if result.get("clips"):
            result["lyrics_review_tool"] = "review_songcut_lyrics"
        return tool_result(result)

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
    ))
    def review_songcut_lyrics(
        job_id: SongcutJobId,
        clip_id: Annotated[str, Field(min_length=1, max_length=80)],
        action: Literal["inspect", "window", "draft"],
        cursor: ReviewCursor = 0,
        start_s: ReviewTime | None = None,
        end_s: ReviewTime | None = None,
        window_ids: ReviewWindows | None = None,
        cues: ReviewCues | None = None,
    ):
        """Review lyrics against a completed clip's rendered audio. Inspect first for the full
        draft and suspect intervals. Window re-transcribes up to 31 seconds locally and returns
        anchors [index, absolute seconds, token]. Ask for overlapping windows across the track.
        Draft saves a separate LRC using checked windows and line cues. Window IDs are inferred
        from the available evidence unless you explicitly limit them. Each cue has anchor
        'window_id:index', text and optional kind 'lyric', 'uncertain' or 'clear'. Use clear
        with empty text for an instrumental boundary. Uncertain cues are marked in the LRC.
        Preserve audible repetitions, mark unclear words, and never guess timestamps.
        Read the songcut guide before editing.
        """
        try:
            poll_budget.check()
            result = poll(job_id, settings)
            clip = next((item for item in result.get("clips", []) if item["id"] == clip_id), None)
            if not clip or clip.get("status") != "complete":
                raise ValueError("select a completed clip reported by get_songcut")
            bundle = Path(clip["bundle_json"]).resolve()
            if not bundle.is_relative_to(Path(result["output"]).resolve()):
                raise ValueError("songcut bundle is outside the job output directory")
            review = SongcutLyricReview(bundle, settings)
            if action == "inspect":
                return tool_result(review.inspect(cursor))
            if action == "window" and start_s is not None and end_s is not None:
                return tool_result(review.window(start_s, end_s))
            if action == "draft" and cues:
                return tool_result(review.write_draft(cues, window_ids))
            raise ValueError("window needs start_s and end_s, draft needs cues with window anchors")
        except (KeyError, OSError, RuntimeError, ValueError) as exc:
            return tool_result({"status": "failed", "error": str(exc)})
