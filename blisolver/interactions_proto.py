"""Dependency-free protobuf decoder for bilibili's command-danmaku view endpoint
(`x/v2/dm/web/view`, `DmWebViewReply`). Stdlib only, matching `danmaku_proto.py`'s ethos.

Command danmaku (互动弹幕) are the uploader's on-screen interactive widgets — a separate class from
the scrolling census. They arrive as `DmWebViewReply.commandDms` (field 9, repeated `CommandDm`).
Each `CommandDm` carries: `command`(4) the kind tag ("#VOTE#"/"#GRADE#"/…), `content`(5) a short
label, `progress`(6) a timeline anchor in ms, `extra`(9) a JSON string with the actual payload, and
`idStr`(10). We keep exactly those; every other field is skipped. This module DECODES only."""

from __future__ import annotations

from dataclasses import dataclass

from .danmaku_proto import iter_fields


@dataclass(frozen=True)
class RawCommandDm:
    """One `CommandDm`, stripped to the fields we keep. `extra` is the raw JSON string (parsed
    downstream by `interactions.build_interactions`, per `command` kind). `progress_ms` is None when
    the widget carries no timeline anchor (grades typically do not)."""

    command: str
    content: str
    progress_ms: int | None
    extra: str
    id_str: str


def _parse_command_dm(buf: bytes) -> RawCommandDm:
    command = content = extra = id_str = ""
    progress_ms: int | None = None
    for field, wt, val in iter_fields(buf):
        if field == 4 and wt == 2:
            command = val.decode("utf-8", "replace")
        elif field == 5 and wt == 2:
            content = val.decode("utf-8", "replace")
        elif field == 6 and wt == 0:
            progress_ms = val
        elif field == 9 and wt == 2:
            extra = val.decode("utf-8", "replace")
        elif field == 10 and wt == 2:
            id_str = val.decode("utf-8", "replace")
    return RawCommandDm(command=command, content=content, progress_ms=progress_ms,
                        extra=extra, id_str=id_str)


def decode_view(body: bytes) -> list[RawCommandDm]:
    """Parse a `DmWebViewReply`: field 9 = repeated `CommandDm` (length-delimited). An empty body or
    a non-protobuf JSON error body (e.g. `{"code":-352}`, which `iter_fields` cannot walk as valid wire
    format) both yield `[]` rather than raising — the caller treats that as "no command danmaku"."""
    out: list[RawCommandDm] = []
    try:
        for field, wt, val in iter_fields(body):
            if field == 9 and wt == 2:
                out.append(_parse_command_dm(val))
    except (ValueError, IndexError):
        return []
    return out
