"""Register live capture capabilities on the shared Agent Plugin server."""

from __future__ import annotations

import asyncio
from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field, StrictInt

from .. import live_jobs
from ..live_runtime import capture_error, parse_room, probe_room, require_live_runtime

Room = Annotated[str | StrictInt, Field(description="Bilibili live room ID or live.bilibili.com URL")]
LiveJobId = Annotated[str, Field(pattern=live_jobs.JOB_PATTERN, max_length=32)]
Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Cursor = Annotated[int, Field(ge=0)]
PageLimit = Annotated[int, Field(ge=1, le=live_jobs.MAX_PAGE_EVENTS)]


def register(server, settings, probe_budget, start_budget, poll_budget, tool_result):
    local_read = ToolAnnotations(read_only_hint=True, open_world_hint=False)

    def respond(budget, operation, *args, **kwargs) -> CallToolResult:
        try:
            if budget is not None:
                budget.check()
            payload = operation(*args, **kwargs)
        except (OSError, RuntimeError, ToolError, ValueError) as exc:
            payload = {"status": "failed", "error": capture_error(exc)}
        return tool_result(payload)

    def probe(room: Room) -> dict:
        room_id = parse_room(room)
        require_live_runtime()
        return asyncio.run(probe_room(room_id))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
    def probe_live_room(room: Room) -> CallToolResult:
        """Check Bilibili room metadata/status without connecting to its event feed.
        A partial result means live status is unknown. Read blisolver://guidance/references/live.md.
        """
        return respond(probe_budget, probe, room)

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True,
    ))
    def start_live_capture(
        room: Room,
        wait: bool = False,
        duration_s: Seconds | None = None,
        wait_timeout_s: Seconds | None = None,
        output: str | None = None,
    ) -> CallToolResult:
        """Start a read-only Bilibili live capture worker and return its persisted job_id.
        wait allows an offline room to go live. duration_s starts when capture starts.
        Poll get_live_capture, page get_live_events, and stop_live_capture when done.
        Read blisolver://guidance/references/live.md before starting.
        """
        return respond(
            start_budget, live_jobs.start, settings, room,
            wait=wait, duration_s=duration_s, wait_timeout_s=wait_timeout_s, output=output,
        )

    @server.tool(annotations=local_read)
    def get_live_capture(job_id: LiveJobId) -> CallToolResult:
        """Read live job phase or terminal status, summary and artifact paths by job_id."""
        return respond(poll_budget, live_jobs.get, settings, job_id)

    @server.tool(annotations=local_read)
    def get_live_events(
        job_id: LiveJobId, cursor: Cursor = 0, limit: PageLimit = 50
    ) -> CallToolResult:
        """Read journal events in order during or after capture. Start at cursor=0 and reuse
        next_cursor. An empty page with eof=false can gain events later. Readers are independent.
        """
        return respond(poll_budget, live_jobs.events, settings, job_id, cursor, limit)

    @server.tool(annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False,
    ))
    def stop_live_capture(job_id: LiveJobId) -> CallToolResult:
        """Request a graceful live stop, including while waiting. Poll until terminal.
        Accepted events are drained and any available partial artifacts are retained.
        """
        return respond(None, live_jobs.stop, settings, job_id)
