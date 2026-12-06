<div align="center">
  <img src="assets/blisolver-banner.png" alt="BliSolver Banner" width="100%">
  <br>
  <p>
    <a href="README.md">English</a> | <a href="README_zh.md">简体中文</a> | <a href="README_zh-TW.md">繁體中文</a> | <a href="README_ja.md">日本語</a>
  </p>
</div>

---

## Use the terminal workbench

Run `npm --prefix tui ci` with Node.js 24 or later, then `node tui/main.mjs` from the checkout.
The [terminal workbench guide](tui/README.md) covers Python setup, video ingest, live capture,
songcut, and how to reopen saved jobs.

## Agents: start here

**Before operating on a video, read [blisolver-video-ingestion / SKILL.md](skills/blisolver-video-ingestion/SKILL.md).**
It covers runtime checks, video ingestion, live capture, song-cut production, and output
verification. Read the reference for your current workflow. For source edits also follow
[AGENTS.md](AGENTS.md).

- **Fresh clone:** read that Skill directly. Project-skill clients can also discover
  `.agents/skills/blisolver-video-ingestion`, a link to the same canonical content.
- **Plugin install:** install/enable this repository root in an Agent Plugins-compatible host.
  Cloning or connecting MCP does not install a Skill. Verify the host's skill catalog and refresh
  the session if necessary.
- **MCP only:** follow the server instructions to read `blisolver://guidance/SKILL.md`, then the
  current stage's resource. Offline preflight is `blisolver://runtime/doctor.json`.
  Use advertised tool schemas; do not invent tool names or arguments.

See [agent discovery](skills/blisolver-video-ingestion/references/agent-discovery.md) for directory
layout, host support and discovery troubleshooting.

**BliSolver** turns **bilibili.com** and **YouTube** videos into timeline-aligned Atlas bundles:

- 📝 **Transcript with provenance** (reuses platform captions that pass quality checks, or falls back to whisper.cpp)
- 🖼️ **Optional visual notes and OCR** (frame descriptions from a local vision model and a separate burned-in subtitle track)
- 🎵 **Song-cut production / 制作歌切** — audio cutting, recording deduplication, mastering/QC, optional cloud ASR and draft live lyrics.
- **Bilibili live capture / 直播采集** — probe a room, capture and replay interaction events, and export a session summary. The CLI and the same Agent Plugin both expose live capture. See the [Live capture guide](skills/blisolver-video-ingestion/references/live.md).

Video ingestion writes `bundle.md`, `bundle.json`, and optional `frames/` under
`out/<sanitized_title> [<id>-p<part>]/` by default. Summarization and entity extraction happen
downstream in Atlas.

See [SPEC.md](SPEC.md) for the design and [PROTOCOL.md](PROTOCOL.md) for the Atlas-facing contract.

## Song-cut production

`songcut` accepts local audio/video, a supported video URL or BV ID, or a JSON batch manifest.
It downloads selected parts, applies explicit time ranges, checks for matching recordings, and
exports 48 kHz stereo AAC with loudness and true-peak QC. Processing uses 24-bit PCM and preserves
the source file. The default mastering policy preserves dynamics with constant gain.
`--normalization dynamic` enables two-pass dynamic normalization. QC records when the peak
constraint prevents reaching the loudness target.

Install the optional dependencies, then make a local clip:

```bash
uv pip install --python .venv/bin/python -e ".[songcut,mcp]"
.venv/bin/blisolver songcut /path/to/source.wav --start 12 --end 200 --out out/my-song --json
```

For **cloud-assisted live lyrics**, configure `DASHSCOPE_API_KEY` in the local `.env` or secret
environment, plus private S3-compatible storage as described in the
[songcut guide](skills/blisolver-video-ingestion/references/songcut.md). Then:

```bash
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --plan
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --json
```

The cloud chain includes **Filetrans full-file ASR → Flash short-window checks → Omni vocal
presence candidates → word-indexed lyric curation → independent spoken-chat review**.
`--title "Song title" --lookup-lyrics` optionally searches LRCLIB, and
`--reference-lyrics lyrics.txt` uses a local reference. Timing comes from the current performance.
`--reference-audio /path/to/existing.m4a` can be repeated to compare recordings. Local whisper.cpp
is available with `--backend whisper`. The default backend `none` produces audio and QC without
model calls.

Each clip returns paths to `audio.m4a`, `lyrics.lrc`, `lyrics.txt`, `lyrics.json`, word evidence,
`provenance.json`, `dedup.json`, `qc.json`, and its independent songcut `bundle.json`. Audio hashes
bind lyrics to the exact playback file. A confirmed recording match retains the audio and
evidence and skips redundant ASR. Generated lyrics and vocal assessments remain **draft** until
reviewed. Albums, covers, and publication stay downstream. Supply time ranges when cutting a
full concert and establish performer identity from the source.

Repeat the command with the same `--out` to resume. Failed clips are reported individually. The
pipeline records paid submissions before polling and leaves uncertain requests for
reconciliation. The budget uses configurable rate estimates. Creating `STOP` inside the output
root blocks new paid requests while already-submitted Filetrans tasks can still be collected.
MCP exposes `make_songcut` and `get_songcut`. Use `review_songcut_lyrics` to inspect gaps,
recheck time windows of the rendered audio, and save a separate lyric draft.
See the [guide](skills/blisolver-video-ingestion/references/songcut.md) for manifests, all flags,
storage options, cost accounting and recovery.

## Bilibili live capture

`live` records events from an active room, including danmaku, gifts, Super Chat, and paid guard
events. It writes an `events.jsonl` journal and a session summary in JSON and Markdown.

```bash
uv pip install --python .venv/bin/python -e ".[mcp,live]"
.venv/bin/blisolver live 21452505 --probe --json
.venv/bin/blisolver live 21452505 --duration 60 --json
```

Replace the example room ID with your target room. Use `--wait` to wait for it to go live.
Agents can use `probe_live_room`, `start_live_capture`, `get_live_capture`, `get_live_events`,
and `stop_live_capture` over MCP. The [live capture guide](skills/blisolver-video-ingestion/references/live.md)
explains job status, event cursors, and authentication.

## 🌟 Why a Dedicated Tool?

Each video platform has different acquisition requirements:
- **Bilibili** may require login for AI captions and a `Referer` for media or subtitle URLs.
- **YouTube** requires careful original-language caption selection.

BliSolver encapsulates each source behind a **provider** and turns the result into one clean bundle.

## 🛠️ Prerequisites

- **Python 3.11+**
- **ffmpeg** on PATH (used by yt-dlp and the frame stage).
- **A JavaScript runtime** (**deno** recommended, or node) for **YouTube** — yt-dlp needs one to drive YouTube's real web player client. Auto-detected from PATH or standard install locations.
- **whisper.cpp** and a GGML model for local transcription. A supported NVIDIA or Apple Silicon
  setup can accelerate transcription.
- **LM Studio** with a VL model and its mmproj for the optional vision stage. Text-only runs use
  `--no-vision --no-frame-images` and do not need it.
- **Auth (per source):**
  - **Bilibili:** The default uses a **Chrome** profile. Set `BLISOLVER_COOKIES_BROWSER` to select
    another browser or to `none` for public videos in a headless environment. `SESSDATA` is an
    alternative for authenticated access.
  - **YouTube:** None for public videos; optionally a browser profile to unlock age-gated/bot-checked content.

## 📦 Setup

Either interpreter path works. `uv venv` does **not** install `pip` into the environment, so use
`uv pip` rather than `<venv>/bin/pip` when you take the uv route.

```bash
git clone https://github.com/Golenspade/BliSolver.git && cd BliSolver

# with uv
uv venv .venv
uv pip install --python .venv/bin/python -e ".[mcp,frames,vision]"

# or with the standard library
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp,frames,vision]"

test -f .env || cp .env.example .env
.venv/bin/blisolver doctor          # verify what is ready before spending on media
```

For an Agent Plugin runtime with all three workflows, install
`.[mcp,frames,vision,songcut,live]` in the selected environment.

There is no `transcribe` extra: local ASR runs whisper.cpp through the external `whisper-cli`
binary plus a GGML model file, neither of which is a Python package. `doctor` checks the binary and
the weights separately, and prints the command to fetch the weights if they are missing.
Forced ASR validates these dependencies before URL expansion or job creation; uncached automatic
ASR fallback validates them before audio download. See the [operational runbook](skills/blisolver-video-ingestion/references/operational-runbook.md)
for setup and the limits of these checks.

> **Note:** Configure `.env` with your LM Studio endpoint/model and per-source auth. Never commit your `.env`.

## 🔌 Use as an Agent Plugin

This repository *is* an [Agent Plugin](https://agent-plugins.org) — `plugin.json` sits at the root
beside the application, so a compatible client can load the skill and the MCP server directly:

```text
BliSolver/
├── AGENTS.md        # repository agent entry
├── .agents/skills/blisolver-video-ingestion -> ../../skills/blisolver-video-ingestion
├── plugin.json      # Agent Plugins 1.0.0 manifest
├── mcp.json         # one stdio MCP server
├── bin/blisolver-mcp
├── blisolver/       # the application
└── skills/
    └── blisolver-video-ingestion/   # SKILL.md, references/, scripts/
```

**Installation is client-defined.** Clone this repository and point your client at the directory.
See [Compatible Clients](https://agent-plugins.org/compatible-clients) for setup in your client.

Two things are worth knowing before you wire it up:

- **The MCP server needs an interpreter that has the dependencies.** `mcp.json` runs
  `./bin/blisolver-mcp`, which resolves `$BLISOLVER_PYTHON`, then `$PLUGIN_DATA/venv/bin/python`,
  then `<plugin-root>/.venv/bin/python`, then an installed `blisolver`. Run the Setup above first,
  or the server exits with the command to create one.
- **Keep credentials in the runtime environment.** Configure `SESSDATA` and `LMSTUDIO_API_KEY`
  through environment variables or a private `.env`. For public Bilibili videos in a headless
  runtime, use anonymous acquisition and prepare local Whisper for captions that require login.

`mcp.json` sets `BLISOLVER_DATA_DIR` to `${PLUGIN_DATA}`, so caches and bundles land in the
client-managed data directory and survive a plugin update.

### MCP protocol compatibility

The stdio server uses the official Python SDK 2.3 or later in the 2.x series. Refresh an existing
virtual environment with `uv pip install --python .venv/bin/python -e ".[mcp]"`. Modern clients speak MCP
`2026-07-28` with self-describing requests and may discover capabilities through
`server/discover`; SDK-provided legacy negotiation keeps MCP `2025-11-25` clients working through
`initialize`. Because this is a stdio server, it does not use the HTTP-only `stateless_http`
option.

MCP `2026-07-28` removes protocol-session dependence, but BliSolver still has intentional
application state. `extract_transcript` returns an explicit `job_id`; polling tools pass that
handle back, and the corresponding records and results persist under `${PLUGIN_DATA}`. The server
does not rely on an MCP session to remember a job. BliSolver does not currently call roots,
sampling, or MCP protocol logging; introduce MRTR/`input_required` flows; or enable/declare the
Tasks extension.

Tool-level failures (including unknown or expired jobs) carry `isError: true`. Polling returns
matching structured and text JSON payloads. Ingest job handles expire after seven days, while
the bundles remain available. Thread-safe admission limits protect probes, job starts, and
polling. See the [MCP contract](skills/blisolver-video-ingestion/references/mcp-contract.md)
for exact limits, compatibility behavior, and offline wire-test coverage.

## 🚀 Usage

```bash
blisolver ingest <url> [options]
blisolver probe  <url>
blisolver doctor [--json]
blisolver schema [command]
blisolver mcp
```

Use `blisolver schema live` to discover live capture arguments as JSON. For a JSON preflight
report, run `blisolver --format json doctor`.

### Options

| Flag | Description |
|------|-------------|
| `--part N` | Process a specific part index (1-based) |
| `--all-parts` | Process every available part (bilibili) |
| `--force-whisper` | Skip caption reuse, always transcribe |
| `--lang CODE` | Set the spoken language. See the [CLI contract](skills/blisolver-video-ingestion/references/cli-contract.md) for platform behavior |
| `--robust` | Disable `condition_on_previous_text` (good for repetition-loop lectures) |
| `--no-vision` | Skip frame captioning |
| `--dedup-threshold N` | pHash hamming distance to collapse near-duplicate frames (default: 10) |
| `--no-frame-images` | Omit PNGs from `out/` (caption text still recorded) |
| `--ocr` / `--force-ocr` | Run optional hard-subtitle OCR |
| `--danmaku` | Fetch the Bilibili danmaku track with a configured model |
| `--interactions` | Fetch bilibili command interactions (votes/grades) |

### 🔍 Probe

`probe` takes a URL or a complete bare BV identifier and prints a single-line JSON `ProbeResult` to stdout (including title, uploader, duration, parts, `original_language`, and `available_subtitles`) so a caller can estimate workload before an `ingest` run.
Read `status`, `subtitle_status`, and `warnings` too: `partial` with a subtitle access error retains
metadata but does not establish that subtitles are absent. Pause on HTTP 403/412/429 before choosing ASR.

## 📖 Output format

Outputs are written to: `out/<sanitized_title> [<id>-p<part>]/`

- `bundle.md`: The main product Atlas ingests (provenance header + slide-chunked transcript/visual notes)
- `bundle.json`: Precise backing record (contract in PROTOCOL.md)
- `frames/`: Optional directory containing QA PNGs

### Transcript Source Strategy

- **Bilibili:** Prefers human or platform-generated captions that pass quality checks, with Whisper as the fallback. Auto-caption reuse is labeled `auto-sub`. Check the delivered language and provenance when a translated track is selected.
- **YouTube:** `human-sub > auto-sub > whisper`. Prefers human captions on the original-language key.
