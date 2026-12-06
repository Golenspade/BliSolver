"""Local JSON adapter for the BliSolver terminal UI and its existing job stores."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from pydantic import ValidationError

from . import live_jobs
from .cli import parse_args
from .config import Settings
from .songcut.state import redact


def log_tail(path: Path, limit: int = 6000) -> str:
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - limit))
            return redact(handle.read(limit).decode("utf-8", errors="replace"))
    except FileNotFoundError:
        return ""


def list_jobs(settings: Settings) -> list[dict]:
    from .mcp.server import _jobs_dir

    rows = []
    stores = (
        ("atlas", _jobs_dir(settings), "*.json"),
        ("live", settings.cache_dir / "live-jobs", "*/request.json"),
        ("songcut", settings.cache_dir / "songcut-jobs", "*.json"),
    )
    for kind, directory, pattern in stores:
        for path in directory.glob(pattern):
            job_id = path.parent.name if kind == "live" else path.stem
            if not re.fullmatch(r"[a-f0-9]{32}", job_id):
                continue
            try:
                rows.append({"kind": kind, "job_id": job_id, "at": path.stat().st_mtime})
            except FileNotFoundError:
                continue
    latest = sorted(rows, key=lambda row: row["at"], reverse=True)[:100]
    for row in latest:
        kind = row["kind"]
        job_id = row["job_id"]
        try:
            if kind == "live":
                state = live_jobs.get(settings, job_id)
                row["title"] = state.get("room", {}).get("title") or f"Room {state.get('room_id', '?')}"
            elif kind == "atlas":
                state = atlas_job(settings, job_id, include_log=False)
                row["title"] = state.get("title")
            else:
                from .songcut.mcp import poll

                state = poll(job_id, settings)
                row["title"] = ", ".join(clip["id"] for clip in state.get("clips", [])[:3])
            row["status"] = state["status"]
        except (OSError, ValueError, TypeError, KeyError):
            row["status"] = "unknown"
    return latest


def atlas_job(settings: Settings, job_id: str, *, include_log: bool = True) -> dict:
    from .mcp.server import job_status, load_job

    record = load_job(settings, job_id)
    if record is None:
        return {"status": "unknown", "error": "Atlas job not found in the configured cache."}
    state = job_status(record)
    result = state.result or {}
    parts = result.get("parts") or []
    status = state.status
    if parts and any(part.get("ok") for part in parts) and not result.get("ok"):
        status = "partial"
    elif parts and result.get("ok") and all(
        part.get("bundle_json") and Path(part["bundle_json"]).is_file() for part in parts
    ):
        status = "done"
    return {
        "status": status, "title": record.canonical_id, "parts": parts,
        "error": state.error if status != "done" else None,
        "log": log_tail(Path(record.log_path)) if include_log else "",
    }


def songcut_job(settings: Settings, job_id: str) -> dict:
    from .songcut.mcp import poll

    result = poll(job_id, settings)
    log = log_tail(settings.cache_dir / "songcut-jobs" / f"{job_id}.log")
    for clip in result.get("clips") or []:
        path = clip.get("bundle_json")
        if not path:
            continue
        try:
            receipt = json.loads(Path(path).read_text(encoding="utf-8"))
            clip["issues"] = receipt.get("issues") or []
            clip["review_status"] = receipt.get("review_status")
            lyrics = receipt.get("lyrics_lrc")
            if lyrics and Path(lyrics).stat().st_size > 0:
                clip["lyrics_lrc"] = lyrics
        except (OSError, ValueError):
            continue
    return {**result, "log": log}


def dispatch(operation: str, request: dict, settings: Settings) -> dict:
    if operation == "list":
        return {"jobs": list_jobs(settings)}
    if operation == "atlas-start":
        from .mcp.server import start_ingest_job

        url = request["url"]
        flags = request["flags"]
        args = parse_args(["ingest", url, *flags])
        if args.out:
            flags = [*flags, "--out", str(Path(args.out).expanduser().resolve())]
        record = start_ingest_job(url, "auto", settings, ingest_options=flags)
        return {"status": "running", "job_id": record.job_id, "title": record.canonical_id}
    if operation == "atlas-get":
        return atlas_job(settings, request["job_id"])
    if operation == "songcut-start":
        from .songcut.mcp import start

        output = request.get("output")
        return start(
            request["manifest"], settings,
            str(Path(output).expanduser().resolve()) if output else None,
        )
    if operation == "songcut-get":
        return songcut_job(settings, request["job_id"])
    if operation == "live-start":
        return live_jobs.start(settings, **request)
    if operation == "live-get":
        job_id = request["job_id"]
        result = live_jobs.get(settings, job_id)
        if result["status"] != "unknown":
            result["log"] = log_tail(settings.cache_dir / "live-jobs" / job_id / "worker.log")
        return result
    if operation == "live-events":
        return live_jobs.events(settings, request["job_id"], request["cursor"], 100)
    if operation == "live-stop":
        return live_jobs.stop(settings, request["job_id"])
    raise ValueError("Unknown BliSolver terminal operation.")


def main() -> None:
    settings = Settings.load()
    try:
        message = json.load(sys.stdin)
        result = dispatch(message["operation"], message.get("request", {}), settings)
    except ValidationError as exc:
        result = {
            "status": "failed",
            "bridge_error": True,
            "error": "; ".join(row["msg"] for row in exc.errors(include_input=False)),
        }
    except (ImportError, OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        result = {"status": "failed", "bridge_error": True, "error": str(exc)}
    secrets = tuple(filter(None, (
        settings.sessdata, os.getenv("BLISOLVER_SESSDATA"), os.getenv("SESSDATA"),
        os.getenv("DASHSCOPE_API_KEY"), os.getenv("LMSTUDIO_API_KEY"),
        os.getenv("AWS_SECRET_ACCESS_KEY"),
    )))
    print(json.dumps(sanitize(result, secrets), ensure_ascii=False))


def sanitize(value, secrets: tuple[str, ...], *, diagnostic: bool = False):
    if isinstance(value, dict):
        return {key: sanitize(item, secrets, diagnostic=diagnostic or key in {"error", "log"})
                for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize(item, secrets, diagnostic=diagnostic) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return redact(value) if diagnostic else value
    return value


if __name__ == "__main__":
    main()
