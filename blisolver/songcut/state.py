"""Atomic receipts, content identities, and process locks for resumable production."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..state import atomic_json, read_json
from ..state import file_lock as _file_lock

__all__ = ("atomic_json", "file_lock", "identity", "read_json", "redact", "sha256", "valid_artifacts")

_PRIVATE = re.compile(
    r"authorization|api.?key|secret|password|signature|policy|access.?key|"
    r"(?:^|_)file_urls?$|transcription_url|upload_host|url$", re.IGNORECASE,
)


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def identity(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False).encode()).hexdigest()


def redact(value):
    if isinstance(value, dict):
        return {k: "[redacted]" if _PRIVATE.search(k) else redact(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        if value.startswith("data:audio/"):
            return "[audio payload]"
        value = re.sub(r"(?:https?|oss)://[^\s\"<>]+", "[url]", value)
        value = re.sub(r"(?i)Bearer\s+\S+|\bsk-[\w-]+", "[credential]", value)
    return value


def file_lock(path: Path):
    return _file_lock(path, busy_message="songcut output is already in use")


def valid_artifacts(receipt: dict | None) -> bool:
    return bool(receipt and receipt.get("artifacts") and all(
        Path(p).is_file() and sha256(Path(p)) == digest
        for p, digest in receipt["artifacts"].items()
    ))
