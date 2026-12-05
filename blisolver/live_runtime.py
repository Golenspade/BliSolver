"""Shared room input, preflight, and result contracts for live entry points."""

from __future__ import annotations

import math
import re
from importlib import import_module
from pathlib import Path
from urllib.parse import urlsplit

from .schema import SCHEMA_VERSION
from .state import read_json


def parse_room(value: str | int) -> int:
    raw = str(value).strip()
    if not re.fullmatch(r"[0-9]+", raw):
        url = urlsplit(raw)
        path = re.fullmatch(r"/(?:blanc/)?([0-9]+)/?", url.path)
        if url.scheme not in {"http", "https"} or url.netloc != "live.bilibili.com" or not path:
            raise ValueError("use a positive Bilibili room ID or a live.bilibili.com room URL")
        raw = path[1]
    room_id = int(raw)
    if room_id <= 0:
        raise ValueError("Bilibili room ID must be positive")
    return room_id


def require_live_runtime() -> None:
    try:
        import_module("blisolver.live")
    except ImportError as exc:
        raise RuntimeError(
            f"live runtime unavailable ({exc}); install BliSolver with the live extra "
            "in this runtime: uv pip install -e '.[live]'"
        ) from exc


def validate_capture_timing(
    wait: bool, duration_s: float | None, wait_timeout_s: float | None
) -> None:
    for name, value in (("duration", duration_s), ("wait timeout", wait_timeout_s)):
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError(f"{name} must be a finite positive number of seconds")
    if wait_timeout_s is not None and not wait:
        raise ValueError("wait timeout requires waiting for the room to go live")


def room_payload(room_id: int, info: dict) -> dict:
    return {
        "platform": "bilibili",
        "room_id": room_id,
        "real_room_id": info.get("real_room_id", room_id),
        "live_status": info.get("live_status"),
        "is_live": info.get("is_live"),
        "title": info.get("title", ""),
        "anchor_uid": info.get("anchor_uid", 0),
        "live_time": info.get("live_time", ""),
    }


async def probe_room(room_id: int) -> dict:
    from .live.monitor import LiveMonitor

    monitor = LiveMonitor(room_id)
    try:
        room = room_payload(room_id, await monitor.check_status())
        if room["is_live"] is None:
            return {"status": "partial", "warning": "Room status could not be confirmed", **room}
        return {"status": "ok", **room}
    finally:
        await monitor.close()


def capture_artifacts(session) -> dict[str, str]:
    paths: dict[str, Path] = {
        "bundle_dir": session.out_dir,
        "bundle_json": session.bundle_json_path,
        "bundle_md": session.bundle_md_path,
        "events_jsonl": session.jsonl_path,
    }
    return {name: str(path.resolve()) for name, path in paths.items()}


def capture_result(session, summary) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "platform": "bilibili",
        "room_id": session.room_id,
        "real_room_id": summary.real_room_id,
        "ok": summary.capture_complete,
        **capture_artifacts(session),
        "summary": summary.model_dump(mode="json"),
    }


def capture_failure(session, error: str, *, stopped: bool = False) -> dict:
    result = {
        "status": "stopped" if stopped else "failed",
        "ok": False,
        "error": error,
    }
    if stopped:
        result["stop_requested"] = True
    if session is None:
        return result
    result.update(schema_version=SCHEMA_VERSION, platform="bilibili", room_id=session.room_id)
    if not session.owns_output:
        return result
    paths = capture_artifacts(session)
    result.update({name: path for name, path in paths.items() if Path(path).exists()})
    try:
        summary = read_json(session.bundle_json_path)
    except (ValueError, OSError):
        summary = None
    if summary:
        result["summary"] = summary
        result["real_room_id"] = summary["real_room_id"]
    if (summary and summary["duration_s"] > 0) or (
        "events_jsonl" in result and session.jsonl_path.stat().st_size
    ):
        result["status"] = "partial"
    return result


def capture_error(exc: Exception, sessdata: str | None = None) -> str:
    message = str(exc) or type(exc).__name__
    if sessdata:
        message = message.replace(sessdata, "[redacted]")
    return message[:500]
