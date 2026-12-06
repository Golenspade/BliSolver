# BliSolver terminal workbench

From the repository root, with [Node.js 24 or later](https://nodejs.org/), run:

~~~sh
uv venv .venv
uv pip install --python .venv/bin/python -e ".[mcp,live,songcut,frames,vision]"
npm --prefix tui ci
node tui/main.mjs
~~~

Reuse your existing BliSolver environment if you have one. On Windows, use
`.venv/Scripts/python.exe` in the Python install command. `BLISOLVER_PYTHON` can select a different
interpreter. Choose **Doctor · check setup** to see which stages need dependencies or configuration.
Configure credentials privately using BliSolver's existing environment or local `.env` file.
FFmpeg, local Whisper weights, and OCR have their own setup steps listed in the
[runbook](../skills/blisolver-video-ingestion/references/operational-runbook.md).

| Workflow | Typical path |
|---|---|
| **Video to Atlas** | Enter the URL or ID and probe. Pick one part or all parts, set optional OCR, visual captions, language, or interactions under Advanced options, and build. When some parts fail, each successful bundle remains available in Files. |
| **Bilibili live capture** | Enter a room ID or URL and probe. Set waiting and capture durations if needed, then start. Watch the recent event stream and use **X** to request a graceful stop. The journal retains the captured events. |
| **Songcut** | Choose a single file or URL, or load a batch manifest. Enter start and end for a single clip. Validate the plan and run. The default single clip produces audio, with optional lyrics from local Whisper or DashScope. DashScope starts after you confirm the estimated spending limit. |
| **Recent jobs** | Open any of the 100 most recent saved jobs in the configured cache. Use **/** to search by title, status, or ID, **F** to switch the workflow filter, and **R** to refresh. |

Use the arrow keys and Enter to choose or edit. In a workflow form, **F5** runs the probe or validates
the songcut plan and **F6** starts the job. The same actions appear as selectable rows. **Esc** returns to
the previous screen. **F1** expands an error message.

The job screen shows **Ctrl+S** for summary, **Ctrl+L** for logs, **Ctrl+A** for files and, in live
capture, **Ctrl+E** for recent events. In Files, **Enter** opens the selected path and **Ctrl+Y** copies
it using the terminal clipboard. Page Up and Page Down scroll text panes. A terminal at least
44 columns by 12 rows is required. Quit with **Q** from Home or **Ctrl+C**.

The interface uses BliSolver's existing Python workers and cache. Closing it leaves started jobs
available to reopen. Use the same `BLISOLVER_DATA_DIR` and cache configuration when returning to a job.
Stop active live jobs through the confirmation in their detail view. The screen opens at the end
of the journal and keeps up to 400 events in memory. Open the journal file for earlier events. The Python CLI
and Agent Plugin can be used directly from the same checkout.

The job header shows the last successful refresh time in your local timezone. Set
`BLISOLVER_TUI_TRACE=/path/to/blisolver-tui.ndjson` when launching to append a diagnostic trace.
Each line has a timestamp and session process ID. The trace records screen changes, job IDs and
statuses, and backend operation timings. It omits form values, paths to job artifacts, credentials,
and journal contents.

Run the offline keyboard tests with `npm --prefix tui test`.
