"""Persisted live capture jobs and independently paged access to their event journals."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from threading import Thread
from typing import BinaryIO

from .config import PROJECT_ROOT, Settings
from .live_runtime import (
    capture_artifacts,
    capture_error,
    capture_failure,
    capture_result,
    parse_room,
    require_live_runtime,
    room_payload,
    validate_capture_timing,
)
from .state import FileLockBusy, atomic_json, file_lock, read_json

JOB_PATTERN = r"^[a-f0-9]{32}$"
ACTIVE = {"starting", "waiting", "capturing", "stopping"}
MAX_PAGE_EVENTS = 100
MAX_RECENT_EVENTS = 400
_PAGE_BYTES = 256 * 1024
_MAX_EVENT_BYTES = 1024 * 1024
logger = logging.getLogger(__name__)


def _job_dir(settings: Settings, job_id: str) -> Path:
    if not re.fullmatch(JOB_PATTERN, job_id):
        raise ValueError("use the job_id returned by start_live_capture")
    root = (settings.cache_dir / "live-jobs").resolve()
    job = root / job_id
    if job.resolve() != job:
        raise ValueError("invalid live job directory")
    return job


def start(
    settings: Settings,
    room: str | int,
    *,
    wait: bool = False,
    duration_s: float | None = None,
    wait_timeout_s: float | None = None,
    output: str | None = None,
) -> dict:
    room_id = parse_room(room)
    validate_capture_timing(wait, duration_s, wait_timeout_s)
    require_live_runtime()
    job_id = uuid.uuid4().hex
    job = _job_dir(settings, job_id)
    out = Path(output).expanduser().resolve() if output else (
        settings.out_dir.resolve() / "live" / job_id
    )
    job.mkdir(parents=True, exist_ok=False)
    request = {
        "room_id": room_id, "wait": wait, "duration_s": duration_s,
        "wait_timeout_s": wait_timeout_s, "output": str(out),
    }
    atomic_json(job / "request.json", request)
    env = os.environ.copy()
    if settings.sessdata:
        env.setdefault("SESSDATA", settings.sessdata)
    try:
        with (job / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "blisolver.live_jobs", str(job)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log,
                env=env, cwd=PROJECT_ROOT, start_new_session=os.name != "nt",
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )
    except OSError as exc:
        atomic_json(job / "result.json", {
            "status": "failed", "error": f"could not launch live worker: {exc}",
        })
        return _status(job, request)
    Thread(target=process.wait, daemon=True).start()
    atomic_json(job / "process.json", {"pid": process.pid})
    return {"job_id": job_id, "room_id": room_id, "status": "starting"}


def _status(job: Path, request: dict) -> dict:
    base = {"job_id": job.name, "room_id": request["room_id"]}
    result_path = job / "result.json"
    result = read_json(result_path)
    if result is not None:
        return {**base, **result}

    progress = read_json(job / "progress.json") or {}
    if progress:
        try:
            with file_lock(job / "worker.lock"):
                # The worker may have finished between the result read and lock acquisition.
                result = read_json(result_path)
                progress = read_json(job / "progress.json") or progress
        except FileLockBusy:
            phase = "stopping" if (job / "stop").exists() else progress["status"]
            return {**base, **progress, "status": phase}
        if result is not None:
            return {**base, **result}
    else:
        # Before the worker publishes its first phase, the process is the only startup signal.
        from .mcp.server import _pid_alive

        process = read_json(job / "process.json") or {}
        if _pid_alive(process.get("pid")):
            phase = "stopping" if (job / "stop").exists() else "starting"
            return {**base, "status": phase}
        result = read_json(result_path)
        if result is not None:
            return {**base, **result}
        # A very short-lived worker may have published progress just before it exited.
        progress = read_json(job / "progress.json") or {}

    return {
        **base, **progress,
        "status": "partial" if progress.get("events_jsonl") else "failed",
        "ok": False, "error": "live worker exited without finalizing; inspect the saved journal",
    }


def _lookup(settings: Settings, job_id: str) -> tuple[Path, dict]:
    job = _job_dir(settings, job_id)
    request = read_json(job / "request.json")
    if request is None:
        return job, {"job_id": job_id, "status": "unknown", "error": "live job not found"}
    return job, _status(job, request)


def get(settings: Settings, job_id: str) -> dict:
    return _lookup(settings, job_id)[1]


def stop(settings: Settings, job_id: str) -> dict:
    job, state = _lookup(settings, job_id)
    if state["status"] not in ACTIVE:
        return state
    # A job-scoped marker lets the worker drain its queue without signaling a recorded PID.
    (job / "stop").touch()
    return get(settings, job_id)


def _tail_cursor(handle: BinaryIO, size: int, limit: int) -> int:
    # Leave room for one large complete event and a partially written event at the end.
    first = max(0, size - _PAGE_BYTES - 2 * (_MAX_EVENT_BYTES + 1))
    handle.seek(first)
    tail = handle.read(size - first)
    end = tail.rfind(b"\n") + 1
    if len(tail) - end > _MAX_EVENT_BYTES:
        raise ValueError("a journal event exceeds the supported page size")
    cursor = end
    for _ in range(limit):
        if cursor == 0:
            break
        boundary = tail.rfind(b"\n", 0, cursor - 1)
        if boundary < 0 and first:
            if cursor == end:
                raise ValueError("a journal event exceeds the supported page size")
            break
        start = boundary + 1
        if cursor != end and end - start > _PAGE_BYTES:
            break
        cursor = start
    return first + cursor


def events(settings: Settings, job_id: str, cursor: int | None, limit: int) -> dict:
    """Page forward from a byte cursor, or start with the recent window for the TUI."""
    max_events = MAX_RECENT_EVENTS if cursor is None else MAX_PAGE_EVENTS
    if (cursor is not None and cursor < 0) or not 1 <= limit <= max_events:
        raise ValueError(f"use a nonnegative cursor and a limit from 1 to {max_events}")
    _, state = _lookup(settings, job_id)
    status = state["status"]
    if status == "unknown":
        return state
    terminal = status not in ACTIVE
    page = {
        "job_id": job_id, "status": status,
        "events": [], "next_cursor": cursor or 0, "eof": terminal,
    }
    if "events_jsonl" not in state:
        if cursor:
            raise ValueError("journal has no published cursor; start at 0")
        return page
    journal = Path(state["events_jsonl"])
    with journal.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        if cursor is None:
            cursor = _tail_cursor(handle, size, limit)
            page["next_cursor"] = cursor
        if cursor > size:
            raise ValueError("cursor is past the journal; use a returned next_cursor")
        if cursor:
            handle.seek(cursor - 1)
            if handle.read(1) != b"\n":
                raise ValueError("cursor is not on an event boundary; use a returned next_cursor")
        handle.seek(cursor)
        while len(page["events"]) < limit and handle.tell() < size:
            offset = handle.tell()
            line = handle.readline(min(size - offset, _MAX_EVENT_BYTES + 1))
            if len(line) > _MAX_EVENT_BYTES:
                raise ValueError("a journal event exceeds the supported page size")
            if not line.endswith(b"\n"):
                if terminal:
                    page["journal_truncated"] = True
                break
            if page["events"] and handle.tell() - cursor > _PAGE_BYTES:
                break
            try:
                page["events"].append(json.loads(line))
            except ValueError as exc:
                raise ValueError(f"invalid journal event at byte {offset}") from exc
            page["next_cursor"] = handle.tell()
        page["eof"] = terminal and (
            page["next_cursor"] == size or page.get("journal_truncated", False)
        )
    return page


async def _run_capture(job: Path, request: dict) -> dict:
    from .live import LiveSession

    room_id = request["room_id"]
    sessdata = os.getenv("BLISOLVER_SESSDATA") or os.getenv("SESSDATA")
    session = LiveSession(
        room_id, request["output"], sessdata=sessdata,
        wait_for_live=request["wait"], max_duration_s=request["duration_s"],
        wait_timeout_s=request["wait_timeout_s"],
    )
    stop_path = job / "stop"
    if stop_path.exists():
        return capture_failure(session, "Live capture stopped before starting", stopped=True)

    def started(info: dict) -> None:
        paths = capture_artifacts(session)
        atomic_json(job / "progress.json", {
            "status": "capturing", "room": room_payload(room_id, info),
            "events_jsonl": paths["events_jsonl"], "bundle_dir": paths["bundle_dir"],
        })

    task = asyncio.create_task(session.run(on_started=started))
    stopped = False
    try:
        while not task.done():
            if stop_path.exists() and not session.finalizing:
                stopped = True
                task.cancel()
                break
            await asyncio.wait({task}, timeout=0.25)
        summary = await task
    except asyncio.CancelledError:
        if not stopped:
            raise
        return capture_failure(session, "Live capture stopped by request", stopped=True)
    except Exception as exc:  # noqa: BLE001 - return failed/partial acquisitions as data
        error = capture_error(exc, sessdata)
        logger.error("Live capture failed: %s", error)
        return capture_failure(session, error)
    return {"status": "complete", **capture_result(session, summary)}


def run_worker(job: Path) -> None:
    with file_lock(job / "worker.lock"):
        request = read_json(job / "request.json")
        atomic_json(job / "progress.json", {
            "status": "waiting" if request["wait"] else "starting",
        })
        try:
            result = asyncio.run(_run_capture(job, request))
        except Exception as exc:  # noqa: BLE001 - persist startup and worker errors
            secret = os.getenv("BLISOLVER_SESSDATA") or os.getenv("SESSDATA")
            result = {"status": "failed", "ok": False, "error": capture_error(exc, secret)}
        atomic_json(job / "result.json", result)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker(Path(sys.argv[1]))
