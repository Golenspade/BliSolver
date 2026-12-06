<div align="center">
  <img src="assets/blisolver-banner.png" alt="BliSolver 横幅" width="100%">
  <br>
  <p>
    <a href="README.md">English</a> | <a href="README_zh.md">简体中文</a> | <a href="README_zh-TW.md">繁體中文</a> | <a href="README_ja.md">日本語</a>
  </p>
</div>

---

## 使用终端工作台

在仓库根目录用 Node.js 24 或更高版本运行 `npm --prefix tui ci`，然后运行
`node tui/main.mjs`。[终端工作台指南](tui/README.md) 介绍 Python 环境、点播入库、
直播采集、制作歌切以及如何重新打开已有任务。

## Agent 从这里开始

**使用本仓库处理视频前，先读取 [blisolver-video-ingestion / SKILL.md](skills/blisolver-video-ingestion/SKILL.md)。**
它涵盖运行时检查、点播入库、直播采集、制作歌切和产物验收。按当前工作流程读取对应说明。
修改源码时请遵循 [AGENTS.md](AGENTS.md)。

- **刚克隆仓库**：直接读取上述 Skill。支持项目 Skill 的客户端也可以通过
  `.agents/skills/blisolver-video-ingestion` 找到同一份内容。
- **作为插件安装**：在支持 Agent Plugins 的客户端中安装或启用仓库根目录，确认 Skill 已出现在客户端的技能目录中。
  必要时刷新会话。
- **仅连接 MCP**：按服务说明读取 `blisolver://guidance/SKILL.md`，再读取当前步骤对应的资源。
  离线预检使用 `blisolver://runtime/doctor.json`。以服务提供的工具和参数定义为准。

目录布局、客户端支持和发现失败的处理见 [Agent 发现说明](skills/blisolver-video-ingestion/references/agent-discovery.md)。

**BliSolver** 将 **bilibili.com** 和 **YouTube** 视频整理为带时间轴的 Atlas 数据包：

- 📝 **带来源记录的转录**。优先使用通过质量检查的平台字幕，必要时回退到 whisper.cpp。
- 🖼️ **可选的画面说明和 OCR**。本地视觉模型生成抽帧说明，画面内的硬字幕保留独立轨道。
- 🎵 **制作歌切**。按区间裁切音频、比对同一录音、处理响度和峰值，可选云端转写和现场歌词草稿。
- **B 站直播采集**。探测直播间、采集和回放互动事件、导出场次汇总。CLI 和同一个 Agent Plugin 都可以调用。见 [直播采集指南](skills/blisolver-video-ingestion/references/live.md)。

点播入库默认将 `bundle.md`、`bundle.json` 和可选的 `frames/` 写入
`out/<sanitized_title> [<id>-p<part>]/`。摘要和实体提取由下游 Atlas 处理。

设计见 [SPEC.md](SPEC.md)，Atlas 的数据契约见 [PROTOCOL.md](PROTOCOL.md)。

## 制作歌切

`songcut` 接收本地音视频、受支持的视频 URL 或 BV 号，也可以读取 JSON 批次清单。
它获取所选分 P，按给定区间裁切，比对已有录音，输出 48 kHz 双声道 AAC 并检查响度和真峰值。
处理过程使用 24 位 PCM，并保留源文件。默认使用恒定增益保留动态。
`--normalization dynamic` 启用两遍动态响度归一化。受真峰值约束而未达到响度目标时，质检报告会记录。

安装可选依赖，然后制作本地歌切：

```bash
uv pip install --python .venv/bin/python -e ".[songcut,mcp]"
.venv/bin/blisolver songcut /path/to/source.wav --start 12 --end 200 --out out/my-song --json
```

需要**用云端模型制作现场歌词**时，在本地 `.env` 或私有环境变量中配置 `DASHSCOPE_API_KEY`，
并按 [制作歌切指南](skills/blisolver-video-ingestion/references/songcut.md) 设置私有 S3 兼容存储。
用 `--plan` 先检查计划，再执行：

```bash
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --plan
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --json
```

云端流程为 **Filetrans 全文件转写 → Flash 短窗补查 → Omni 演唱候选判断 → 按字词索引整理歌词 → 独立口播复核**。
可使用 `--title "Song title" --lookup-lyrics` 查询 LRCLIB，或用 `--reference-lyrics lyrics.txt` 提供本地参考。
歌词时间来自本次演唱。可重复传入 `--reference-audio /path/to/existing.m4a` 来比对录音。
`--backend whisper` 使用本地 whisper.cpp。默认的 `none` 只制作音频和质检产物。

每个片段返回 `audio.m4a`、`lyrics.lrc`、`lyrics.txt`、`lyrics.json`、字词证据、
`provenance.json`、`dedup.json`、`qc.json` 和独立的歌切 `bundle.json` 等产物的路径。
用音频哈希把歌词绑定到实际播放文件。确认同一录音后保留音频及证据，并跳过重复转写。
生成的歌词和演唱判断都是**待审核草稿**。专辑、封面和发布交由下游处理。
剪整场演出时，请提供每首歌的时间范围，并根据来源确认演唱者身份。

使用相同的 `--out` 重跑可以恢复任务，单曲失败会单独报告。
云端付费提交记录会在轮询前保存，提交结果不明确时等待核对。
预算按可配置单价估算。输出根目录的 `STOP` 文件可阻止新的付费请求，已有 Filetrans 任务仍可查询结果。
MCP 提供 `make_songcut` 和 `get_songcut`。用 `review_songcut_lyrics` 检查歌词缺口、分窗复查实际音频并另存草稿。批次清单、参数、存储、计费和恢复规则见
[制作歌切指南](skills/blisolver-video-ingestion/references/songcut.md)。

## B 站直播采集

`live` 记录直播间的互动事件，包括弹幕、礼物、醒目留言（SC）和上舰事件。产物包括
`events.jsonl` 事件日志和 JSON、Markdown 格式的场次汇总。

```bash
uv pip install --python .venv/bin/python -e ".[mcp,live]"
.venv/bin/blisolver live 21452505 --probe --json
.venv/bin/blisolver live 21452505 --duration 60 --json
```

把示例房间号替换为目标房间号。使用 `--wait` 可以等待开播。
Agent 可通过 MCP 调用 `probe_live_room`、`start_live_capture`、`get_live_capture`、
`get_live_events` 和 `stop_live_capture`。
任务状态、事件游标和登录设置见 [直播采集指南](skills/blisolver-video-ingestion/references/live.md)。

## 🌟 为什么需要专用工具？

各平台的获取条件不同：

- **Bilibili** 的 AI 字幕可能需要登录，媒体或字幕 URL 可能需要 `Referer`。
- **YouTube** 需要准确选择与原声语言对应的字幕。

BliSolver 用各平台的 Provider 处理这些差异，输出结构统一的数据包。

## 🛠️ 环境要求

- **Python 3.11+**。
- **ffmpeg** 需在 PATH 中，用于 yt-dlp 和抽帧。
- **JavaScript 运行时**用于 **YouTube**。推荐 **deno**，也支持 node。工具会从 PATH 或常见安装位置检测。
- **whisper.cpp** 和 GGML 模型用于本地转写。受支持的 NVIDIA 或 Apple Silicon 环境可以加速。
- **LM Studio**、视觉模型及其 mmproj 用于可选的视觉说明。纯文本任务可使用 `--no-vision --no-frame-images`。
- **平台登录**
  - **Bilibili** 默认使用 **Chrome** 浏览器配置。用 `BLISOLVER_COOKIES_BROWSER` 选择其他浏览器，
    或设为 `none`，在无浏览器环境中匿名获取公开视频。也可使用 `SESSDATA` 登录。
  - **YouTube** 公开视频默认匿名访问。遇到年龄限制或机器人验证时，可选择使用浏览器配置。

## 📦 安装与配置

使用 uv 或 Python 标准库均可。通过 `uv venv` 创建环境后，用 `uv pip` 安装依赖。

```bash
git clone https://github.com/Golenspade/BliSolver.git && cd BliSolver

# 使用 uv
uv venv .venv
uv pip install --python .venv/bin/python -e ".[mcp,frames,vision]"

# 或使用标准库
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp,frames,vision]"

test -f .env || cp .env.example .env
.venv/bin/blisolver doctor
```

如果 Agent Plugin 需要同时支持点播、直播和歌切，请在选定的环境中安装
`.[mcp,frames,vision,songcut,live]`。

本地转写依赖外部可执行文件 `whisper-cli` 和 GGML 模型。安装 Python 依赖以外，还需要准备这两项。
`doctor` 会分别检查它们，并在模型缺失时给出下载命令。强制转写在解析 URL 或创建任务前检查依赖；
无缓存的自动回退会在下载音频前检查。详见 [运行维护手册](skills/blisolver-video-ingestion/references/operational-runbook.md)。

> 请在私有 `.env` 中配置 LM Studio 接口、模型和各平台的凭据，并将这个文件保留在本机。

## 🔌 作为 Agent Plugin 使用

这个仓库本身就是一个 [Agent Plugin](https://agent-plugins.org)。
兼容客户端可从根目录加载 Skill 和 MCP 服务：

```text
BliSolver/
├── AGENTS.md        # 仓库 Agent 入口
├── .agents/skills/blisolver-video-ingestion -> ../../skills/blisolver-video-ingestion
├── plugin.json      # Agent Plugins 1.0.0 清单
├── mcp.json         # 一个 stdio MCP 服务
├── bin/blisolver-mcp
├── blisolver/       # 应用源码
└── skills/
    └── blisolver-video-ingestion/   # SKILL.md、references/、scripts/
```

**安装方式由客户端决定。** 克隆仓库后，将仓库目录交给客户端。详见
[兼容客户端](https://agent-plugins.org/compatible-clients)。

- **使用安装了依赖的解释器。** `mcp.json` 启动 `./bin/blisolver-mcp`，按
  `$BLISOLVER_PYTHON`、`$PLUGIN_DATA/venv/bin/python`、`<plugin-root>/.venv/bin/python`、已安装的
  `blisolver` 的顺序查找运行环境。请先完成安装。
- **凭据由运行环境提供。** 通过环境变量或私有 `.env` 配置 `SESSDATA` 和 `LMSTUDIO_API_KEY`。
  无浏览器的运行环境可匿名处理 B 站公开视频，并为无法获取的登录字幕准备本地 Whisper。

`mcp.json` 将 `BLISOLVER_DATA_DIR` 设为 `${PLUGIN_DATA}`，缓存和产物会保存在客户端管理的数据目录中，
插件更新后仍可使用。

### MCP 协议兼容性

stdio 服务使用官方 Python SDK 2.x 的 `MCPServer`。现代客户端通过 MCP `2026-07-28` 使用自描述请求和
`server/discover`，旧客户端可通过 `initialize` 协商 MCP `2025-11-25`。HTTP 专用的 `stateless_http`
设置仅适用于 HTTP 传输。

`extract_transcript` 等启动工具返回明确的 `job_id`。轮询时需要传回该 ID，
任务记录和产物会保存在 `${PLUGIN_DATA}` 中，可跨 MCP 服务重启查询。
当前任务由应用管理，使用工具层的任务句柄。

工具级失败（包括未知或过期任务）返回 `isError: true`。轮询返回内容一致的结构化数据和 JSON 文本。
入库任务句柄七天后过期，数据包仍可使用。探测、启动任务和轮询均有限流。
兼容行为、调用限制和离线测试见 [MCP 契约](skills/blisolver-video-ingestion/references/mcp-contract.md)。

## 🚀 使用方法

```bash
blisolver ingest <url> [options]
blisolver probe  <url>
blisolver doctor [--json]
blisolver mcp
```

### 入库选项

| 参数 | 作用 |
|---|---|
| `--part N` | 处理指定分 P，从 1 开始 |
| `--all-parts` | 处理 B 站视频的所有可用分 P |
| `--force-whisper` | 直接使用本地 ASR 转写 |
| `--lang CODE` | 指定原声语言。各平台的行为见 [CLI 契约](skills/blisolver-video-ingestion/references/cli-contract.md) |
| `--robust` | 关闭 `condition_on_previous_text`，可用于出现重复转写的片段 |
| `--no-vision` | 跳过画面抽帧和视觉说明 |
| `--dedup-threshold N` | 去除相似画面的 pHash 汉明距离阈值，默认 10 |
| `--no-frame-images` | 省略输出的 PNG，保留画面说明 |
| `--ocr` / `--force-ocr` | 提取画面内的硬字幕，保留独立时间轴 |
| `--danmaku` | 使用已配置的模型获取 B 站弹幕轨道 |
| `--interactions` | 获取 B 站互动投票和评分 |

### 🔍 点播探测

`probe` 接收视频 URL 或完整的 BV 号，向 stdout 输出一行 JSON `ProbeResult`。
结果包含标题、UP 主、时长、分 P、`original_language` 和 `available_subtitles`，可在入库前估算工作量。

一并检查 `status`、`subtitle_status` 和 `warnings`。字幕访问失败时，`partial` 结果仍保留元数据，
字幕可用性需进一步核实。遇到 HTTP 403、412 或 429 时，请暂停请求并先检查访问条件。

## 📖 输出格式

点播产物默认位于 `out/<sanitized_title> [<id>-p<part>]/`：

- `bundle.md`：Atlas 使用的来源信息、转录和画面说明。
- `bundle.json`：结构化记录，遵循 [PROTOCOL.md](PROTOCOL.md)。
- `frames/`：可选的画面 PNG，用于复核。

### 字幕策略

- **Bilibili** 优先使用通过质量检查的人工或平台字幕，必要时回退到 Whisper。复用的平台自动字幕标记为
  `auto-sub`。选中翻译轨时，请查看交付语言和来源记录。
- **YouTube** 的获取顺序为 `human-sub > auto-sub > whisper`，优先选择匹配原声语言的人工字幕。
