# Bilibili live capture

Capture room interactions from the time the worker connects. The event journal can be read while
running and replayed after the session ends. It covers danmaku, gifts, Super Chat, paid guard
events, and system events supplied by the collector. The outputs are a live session bundle and
journal. Video or audio recording, historical backfill, and sending interactions are outside
this workflow.

## Preflight

Read `blisolver://runtime/doctor.json` or run the Skill's `doctor --json` command. Check
`live-runtime` under the `live` stage. If the selected runtime lacks the dependencies, install
the `live` extra there. A complete Agent Plugin environment can use:

```sh
uv pip install --python .venv/bin/python -e ".[mcp,live]"
```

Use the supplied numeric room ID or `https://live.bilibili.com/<room_id>` URL. The probe reports
room metadata without opening the WebSocket. A partial probe with `is_live: null` means the
probe could not establish the state. For authenticated capture, configure `BLISOLVER_SESSDATA`
or its fallback `SESSDATA` in the runtime's private environment or local `.env`. Do not send
cookies in tool arguments. The server records the room and requested timing, never the cookie.

## MCP workflow

1. Call `probe_live_room` with `{"room": "<confirmed room ID or URL>"}`. Confirm the room and its
   state. If it is offline and waiting was requested, use `wait: true` at start.
2. Call `start_live_capture` with `room` and any requested `wait`, `duration_s`,
   `wait_timeout_s`, or `output`. Preserve the returned `job_id`. Each start opens a new
   session. `duration_s` limits capture after startup. `wait_timeout_s` limits waiting for the
   stream and requires `wait: true`. With both omitted the job runs until it detects the end,
   is stopped, or fails. An explicit `output` is a local session directory. A directory with
   existing live journal or summary artifacts is refused. Leave it unset for a unique directory
   under the server's configured output root.
3. Poll `get_live_capture` with the handle. Active phases are `starting`, `waiting`,
   `capturing`, and `stopping`. Poll every few seconds or less often for a long capture.
   `capturing` means the collector has started. Check the journal for received events.
   Jobs and their handles survive restarting the MCP server when it uses the same data directory.
4. Use `get_live_events` to read the journal during or after capture. Start with `cursor: 0`,
   optional `limit` of 1–100, and pass the returned `next_cursor` back unchanged. Cursors are
   byte offsets at complete event boundaries, scoped to the job. Each reader has its own cursor.
   The page may contain fewer than the requested events. An empty page with `eof: false` can
   gain events, including while the capture is starting. `eof: true` means no more complete
   events can be read from this session. `journal_truncated: true` flags an incomplete final
   line after an interrupted worker.
5. Call `stop_live_capture` to end an active job or stop waiting for a room. The request is
   idempotent. Poll for the terminal result. The worker closes the collector and drains accepted
   events before returning. A stop during finalization can race with natural completion.

| Terminal status | Meaning |
|---|---|
| `complete` | The stream ended or the requested duration was reached and summaries were written |
| `partial` | Capture stopped early, failed after capture started, or the worker died with a published journal. Inspect available paths and summary |
| `stopped` | An explicit stop ended startup or waiting before meaningful capture |
| `failed` | Startup or acquisition failed without a usable capture. Any available diagnostic artifacts are included |
| `unknown` | No job exists for that handle in the configured store |

Use returned `bundle_json`, `bundle_md`, and `events_jsonl` paths. A terminal result may include the
summary inline. `capture_complete` and `dropped_event_count` describe the recorded interval in that
summary. A partial result can lack one or both summaries. Socket reconnects are supplied by the
upstream client. Delivery is not guaranteed exactly once, and there is no resume into an existing
journal.

One writer drains a bounded queue and flushes each event into the journal. Queue overflow counts
dropped events and marks the capture incomplete. A crash can still lose recently flushed writes.
Event readers use independent journal cursors. The capture keeps recorded events in memory for
the final summary, so memory use grows with the number of events in a session.

## Local CLI

With the Skill's `SCRIPTS` variable pointing to its scripts directory:

```sh
python3 "$SCRIPTS/blisolver_cli.py" live "$ROOM" --probe --json
python3 "$SCRIPTS/blisolver_cli.py" live "$ROOM" --duration 60 --json
python3 "$SCRIPTS/blisolver_cli.py" live "$ROOM" --wait --wait-timeout 600 --duration 60 --json
```

The capture command runs in the foreground. Ctrl-C requests shutdown, preserves the artifacts
that were written, and exits with code 130. Failures exit nonzero. With `--json`, stdout contains
one probe or final result object and stderr carries progress. Use MCP when the agent needs to
poll, read events, or stop the worker through a job handle.
