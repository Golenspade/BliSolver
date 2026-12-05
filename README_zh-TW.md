<div align="center">
  <img src="assets/blisolver-banner.png" alt="BliSolver 橫幅" width="100%">
  <br>
  <p>
    <a href="README.md">English</a> | <a href="README_zh.md">简体中文</a> | <a href="README_zh-TW.md">繁體中文</a> | <a href="README_ja.md">日本語</a>
  </p>
</div>

---

## Agent 從這裡開始

**使用此儲存庫處理影片前，請先閱讀 [blisolver-video-ingestion / SKILL.md](skills/blisolver-video-ingestion/SKILL.md)。**
內容涵蓋執行環境檢查、隨選影片匯入、直播互動擷取、歌切製作及產出驗證。請依目前的工作流程閱讀對應說明。
修改原始碼時請遵循 [AGENTS.md](AGENTS.md)。

- **剛複製儲存庫**：直接閱讀上述 Skill。支援專案 Skill 的用戶端也可透過
  `.agents/skills/blisolver-video-ingestion` 找到同一份內容。
- **以外掛安裝**：在支援 Agent Plugins 的用戶端中安裝或啟用儲存庫根目錄，確認 Skill 已出現在用戶端的技能清單。
  如有需要，可重新整理工作階段。
- **僅連線至 MCP**：依伺服器說明讀取 `blisolver://guidance/SKILL.md`，再讀取目前步驟的資源。
  離線預檢使用 `blisolver://runtime/doctor.json`。請以伺服器提供的工具及參數定義為準。

目錄配置、用戶端支援與探索問題的處理方式，請參閱 [Agent 探索說明](skills/blisolver-video-ingestion/references/agent-discovery.md)。

**BliSolver** 將 **bilibili.com** 和 **YouTube** 影片整理成具備時間軸的 Atlas 資料包：

- 📝 **保留來源的轉錄**。優先採用通過品質檢查的平台字幕，必要時改用 whisper.cpp。
- 🖼️ **選用畫面說明與 OCR**。本機視覺模型產生影格說明，畫面內的硬字幕保留獨立軌道。
- 🎵 **歌切製作**。依時間範圍剪輯音訊、比對同一錄音、處理響度與真峰值，可選用雲端轉錄和現場歌詞草稿。
- **B 站直播擷取**。探測直播間、擷取與重播互動事件、匯出場次摘要。CLI 和同一個 Agent Plugin 都可使用。請參閱[直播擷取指南](skills/blisolver-video-ingestion/references/live.md)。

隨選影片匯入預設將 `bundle.md`、`bundle.json` 和選用的 `frames/` 寫入
`out/<sanitized_title> [<id>-p<part>]/`。摘要和實體擷取由下游的 Atlas 處理。

設計請參閱 [SPEC.md](SPEC.md)，Atlas 資料契約請參閱 [PROTOCOL.md](PROTOCOL.md)。

## 歌切製作

`songcut` 接受本機音訊或影片、支援的影片網址或 BV 號，也能讀取 JSON 批次清單。
它會取得所選分段、依指定區間剪輯、比對既有錄音，並匯出 48 kHz 雙聲道 AAC，檢查響度和真峰值。
處理過程使用 24 位元 PCM，保留來源檔案。預設採用固定增益，以保留動態範圍。
`--normalization dynamic` 可啟用兩遍動態響度正規化。真峰值限制導致響度未達目標時，品質報告會記錄此情況。

安裝選用套件後，即可製作本機歌切：

```bash
uv pip install --python .venv/bin/python -e ".[songcut,mcp]"
.venv/bin/blisolver songcut /path/to/source.wav --start 12 --end 200 --out out/my-song --json
```

若要**使用雲端模型製作現場歌詞**，請在本機 `.env` 或私有環境變數中設定 `DASHSCOPE_API_KEY`，
並依[歌切製作指南](skills/blisolver-video-ingestion/references/songcut.md)設定私有的 S3 相容儲存空間。
請先用 `--plan` 檢查計畫，再執行：

```bash
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --plan
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --json
```

雲端流程為 **Filetrans 全檔轉錄 → Flash 短區間複查 → Omni 演唱候選判定 → 依字詞索引整理歌詞 → 獨立複核口語段落**。
可用 `--title "Song title" --lookup-lyrics` 查詢 LRCLIB，或用 `--reference-lyrics lyrics.txt` 提供本機參考歌詞。
時間標記來自這次演唱。可重複傳入 `--reference-audio /path/to/existing.m4a` 以比對錄音。
`--backend whisper` 使用本機 whisper.cpp。預設的 `none` 只製作音訊與品質報告。

每個片段會回傳 `audio.m4a`、`lyrics.lrc`、`lyrics.txt`、`lyrics.json`、字詞證據、
`provenance.json`、`dedup.json`、`qc.json` 和獨立的歌切 `bundle.json` 等產出路徑。
音訊雜湊將歌詞與實際播放檔案綁定。確認為同一錄音時，保留音訊及證據並略過重複轉錄。
生成的歌詞和演唱判定皆為**待審草稿**。專輯、封面和發布由下游處理。
剪輯整場演出時，請提供每首歌的時間範圍，並從來源確認演唱者身分。

以相同的 `--out` 重新執行可恢復工作，失敗的片段會個別回報。
系統會在輪詢前儲存付費提交記錄，結果不明的提交留待核對。
預算依可調整的單價估算。在輸出根目錄放置 `STOP` 檔案，可阻擋新的付費請求。已提交的 Filetrans 工作仍可查詢結果。
MCP 提供 `make_songcut` 和 `get_songcut`。批次清單、參數、儲存、費用與恢復規則請參閱
[歌切製作指南](skills/blisolver-video-ingestion/references/songcut.md)。

## B 站直播擷取

`live` 會記錄直播間的互動事件，包括彈幕、禮物、醒目留言（SC）和上艦事件。
它會寫入 `events.jsonl` 事件日誌，以及 JSON 和 Markdown 格式的場次摘要。

```bash
uv pip install --python .venv/bin/python -e ".[mcp,live]"
.venv/bin/blisolver live 21452505 --probe --json
.venv/bin/blisolver live 21452505 --duration 60 --json
```

請以目標房間號碼取代範例房間號碼。使用 `--wait` 可以等候開播。
Agent 可透過 MCP 呼叫 `probe_live_room`、`start_live_capture`、`get_live_capture`、
`get_live_events` 和 `stop_live_capture`。
工作狀態、事件游標與登入設定請參閱[直播擷取指南](skills/blisolver-video-ingestion/references/live.md)。

## 🌟 為什麼需要專用工具？

各平台的擷取條件不同：

- **Bilibili** 的 AI 字幕可能要求登入，媒體或字幕網址可能要求 `Referer`。
- **YouTube** 需要準確選擇與原聲語言相符的字幕。

BliSolver 透過各平台的 Provider 處理這些差異，輸出結構一致的資料包。

## 🛠️ 環境需求

- **Python 3.11+**。
- **ffmpeg** 需在 PATH 中，供 yt-dlp 和影格擷取使用。
- **JavaScript 執行環境**供 **YouTube** 使用。建議使用 **deno**，也支援 node。工具會從 PATH 或常見安裝位置偵測。
- **whisper.cpp** 和 GGML 模型用於本機轉錄。受支援的 NVIDIA 或 Apple Silicon 環境可加速轉錄。
- **LM Studio**、視覺模型和 mmproj 用於選用的畫面說明。純文字作業可使用 `--no-vision --no-frame-images`。
- **平台登入**
  - **Bilibili** 預設使用 **Chrome** 瀏覽器設定檔。以 `BLISOLVER_COOKIES_BROWSER` 選擇其他瀏覽器，
    或設為 `none`，在無瀏覽器環境中匿名擷取公開影片。也可使用 `SESSDATA` 登入。
  - **YouTube** 公開影片預設匿名存取。遇到年齡限制或機器人驗證時，可選擇使用瀏覽器設定檔。

## 📦 安裝與設定

可使用 uv 或 Python 標準函式庫。透過 `uv venv` 建立環境後，請用 `uv pip` 安裝套件。

```bash
git clone https://github.com/Golenspade/BliSolver.git && cd BliSolver

# 使用 uv
uv venv .venv
uv pip install --python .venv/bin/python -e ".[mcp,frames,vision]"

# 或使用標準函式庫
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp,frames,vision]"

test -f .env || cp .env.example .env
.venv/bin/blisolver doctor
```

若 Agent Plugin 需要同時支援隨選影片、直播及歌切，請在選定的環境中安裝
`.[mcp,frames,vision,songcut,live]`。

本機轉錄仰賴外部執行檔 `whisper-cli` 和 GGML 模型。安裝 Python 套件後，還需要準備這兩項。
`doctor` 會分別檢查兩者，缺少模型時會顯示下載指令。強制轉錄會在解析網址或建立工作前檢查依賴項。
需要從頭進行自動轉錄時，會在下載音訊前檢查。詳見[操作手冊](skills/blisolver-video-ingestion/references/operational-runbook.md)。

> 請在私有的 `.env` 中設定 LM Studio 的端點、模型和各平台的憑證，並將該檔案保留在本機。

## 🔌 以 Agent Plugin 使用

這個儲存庫本身即為 [Agent Plugin](https://agent-plugins.org)。
相容的用戶端可從根目錄載入 Skill 和 MCP 伺服器：

```text
BliSolver/
├── AGENTS.md        # 儲存庫的 Agent 入口
├── .agents/skills/blisolver-video-ingestion -> ../../skills/blisolver-video-ingestion
├── plugin.json      # Agent Plugins 1.0.0 資訊清單
├── mcp.json         # 一個 stdio MCP 伺服器
├── bin/blisolver-mcp
├── blisolver/       # 應用程式原始碼
└── skills/
    └── blisolver-video-ingestion/   # SKILL.md、references/、scripts/
```

**安裝方式由用戶端決定。** 複製儲存庫後，將其目錄交給用戶端。詳見
[相容用戶端](https://agent-plugins.org/compatible-clients)。

- **使用已安裝套件的直譯器。** `mcp.json` 會啟動 `./bin/blisolver-mcp`，依序查找
  `$BLISOLVER_PYTHON`、`$PLUGIN_DATA/venv/bin/python`、`<plugin-root>/.venv/bin/python`、已安裝的
  `blisolver`。請先完成安裝步驟。
- **由執行環境提供憑證。** 透過環境變數或私有的 `.env` 設定 `SESSDATA` 和 `LMSTUDIO_API_KEY`。
  無瀏覽器的執行環境可匿名處理 B 站公開影片，並準備本機 Whisper 來處理需要登入才能取得的字幕。

`mcp.json` 將 `BLISOLVER_DATA_DIR` 設為 `${PLUGIN_DATA}`，快取和產出會存放在用戶端管理的資料目錄，
外掛更新後仍可使用。

### MCP 協定相容性

stdio 伺服器使用官方 Python SDK 2.x 的 `MCPServer`。現代用戶端可透過 MCP `2026-07-28` 使用自描述請求與
`server/discover`，舊版用戶端可透過 `initialize` 協商 MCP `2025-11-25`。HTTP 專用的 `stateless_http`
設定僅適用於 HTTP 傳輸。

`extract_transcript` 等啟動工具會回傳 `job_id`。輪詢時須傳回該 ID。
工作記錄與產出保存在 `${PLUGIN_DATA}`，MCP 伺服器重新啟動後仍可查詢。
工作由應用程式管理，透過工具層的識別碼存取。

工具層級的失敗（包含找不到或逾期的工作）會回傳 `isError: true`。
輪詢會回傳內容相同的結構化資料和 JSON 文字。匯入工作的識別碼七日後到期，資料包仍可使用。
探測、啟動工作和輪詢皆有頻率限制。相容行為、呼叫限制與離線測試請參閱
[MCP 契約](skills/blisolver-video-ingestion/references/mcp-contract.md)。

## 🚀 使用方式

```bash
blisolver ingest <url> [options]
blisolver probe  <url>
blisolver doctor [--json]
blisolver mcp
```

### 匯入選項

| 參數 | 用途 |
|---|---|
| `--part N` | 處理指定分段，從 1 開始 |
| `--all-parts` | 處理 B 站影片的所有可用分段 |
| `--force-whisper` | 直接使用本機 ASR 轉錄 |
| `--lang CODE` | 指定原聲語言。各平台行為請參閱 [CLI 契約](skills/blisolver-video-ingestion/references/cli-contract.md) |
| `--robust` | 關閉 `condition_on_previous_text`，可用於轉錄反覆重複的片段 |
| `--no-vision` | 略過影格擷取和畫面說明 |
| `--dedup-threshold N` | 用來去除相似畫面的 pHash 漢明距離門檻，預設為 10 |
| `--no-frame-images` | 省略輸出的 PNG，保留畫面說明 |
| `--ocr` / `--force-ocr` | 擷取畫面中的硬字幕，保留獨立時間軸 |
| `--danmaku` | 使用已設定的模型取得 B 站彈幕軌道 |
| `--interactions` | 取得 B 站互動投票與評分 |

### 🔍 隨選影片探測

`probe` 接受影片網址或完整的 BV 號，向 stdout 輸出一行 JSON `ProbeResult`。
結果包含標題、上傳者、長度、分段、`original_language` 和 `available_subtitles`，可在匯入前估算工作量。

請同時檢查 `status`、`subtitle_status` 和 `warnings`。
字幕存取失敗時，`partial` 結果仍保留中繼資料，字幕可用性需進一步確認。
遇到 HTTP 403、412 或 429 時，請暫停請求並先檢查存取條件。

可使用 [10 部知識影片和 Vlog 候選](docs/testing/video-bucket-20260905.md) 分階段驗證。

## 📖 輸出格式

隨選影片的產出預設位於 `out/<sanitized_title> [<id>-p<part>]/`：

- `bundle.md`：Atlas 使用的來源資訊、轉錄和畫面說明。
- `bundle.json`：結構化記錄，遵循 [PROTOCOL.md](PROTOCOL.md)。
- `frames/`：選用的畫面 PNG，供複核使用。

### 字幕策略

- **Bilibili** 優先採用通過品質檢查的人工字幕或平台字幕，必要時改用 Whisper。
  重用的平台自動字幕標記為 `auto-sub`。選用翻譯軌道時，請確認輸出語言和來源記錄。
- **YouTube** 的擷取順序為 `human-sub > auto-sub > whisper`，優先選擇與原聲語言相符的人工字幕。
