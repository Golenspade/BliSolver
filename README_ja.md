<div align="center">
  <img src="assets/blisolver-banner.png" alt="BliSolver のバナー" width="100%">
  <br>
  <p>
    <a href="README.md">English</a> | <a href="README_zh.md">简体中文</a> | <a href="README_zh-TW.md">繁體中文</a> | <a href="README_ja.md">日本語</a>
  </p>
</div>

---

## エージェント向けガイド

**動画を処理する前に、[blisolver-video-ingestion / SKILL.md](skills/blisolver-video-ingestion/SKILL.md) を読んでください。**
実行環境の確認、オンデマンド動画の取り込み、ライブ配信の収集、歌の切り抜き、成果物の検証を扱います。
作業に該当するリファレンスを参照してください。ソースコードを変更する場合は [AGENTS.md](AGENTS.md) にも従ってください。

- **クローン直後**：上記の Skill を直接参照できます。プロジェクト内の Skill を検出できるクライアントは、
  `.agents/skills/blisolver-video-ingestion` から同じ内容を読み込めます。
- **プラグインとしてインストール**：Agent Plugins に対応したクライアントにリポジトリのルートを登録し、
  Skill がクライアントの一覧に表示されることを確認してください。必要に応じてセッションを再読み込みしてください。
- **MCP のみを利用**：サーバーの案内に従って `blisolver://guidance/SKILL.md` と現在の工程に対応するリソースを
  読み取ってください。オフラインの事前チェックは `blisolver://runtime/doctor.json` で実行できます。
  ツール名と引数はサーバーが公開する定義を参照してください。

ディレクトリ構成、対応クライアント、Skill を検出できないときの対処方法は
[エージェントの検出ガイド](skills/blisolver-video-ingestion/references/agent-discovery.md) を参照してください。

**BliSolver** は、**bilibili.com** と **YouTube** の動画をタイムライン付きの Atlas バンドルにまとめます。

- 📝 **出典情報付きの文字起こし**。品質チェックを通過したプラットフォーム字幕を再利用し、必要に応じて whisper.cpp で文字起こしします。
- 🖼️ **オプションの画面説明と OCR**。ローカルの視覚モデルでフレームを説明し、焼き付け字幕は独立したトラックに記録します。
- 🎵 **歌の切り抜き**。範囲を指定して音声を切り出し、同一録音の照合、ラウドネスとピークの調整を行います。クラウド文字起こしとライブ歌詞の下書きはオプションです。
- **Bilibili ライブ配信の収集**。配信ルームの状態を確認し、インタラクションイベントを収集・再生して配信ごとの集計を出力します。CLI と Agent Plugin のどちらからも利用できます。[ライブ配信収集ガイド](skills/blisolver-video-ingestion/references/live.md)

オンデマンド動画の取り込みでは、既定で `out/<sanitized_title> [<id>-p<part>]/` に
`bundle.md`、`bundle.json`、オプションの `frames/` を出力します。
要約とエンティティ抽出は、後段の Atlas が行います。

設計の詳細は [SPEC.md](SPEC.md)、Atlas 向けのデータ契約は [PROTOCOL.md](PROTOCOL.md) を参照してください。

## 歌の切り抜き

`songcut` はローカルの音声・動画、対応する動画 URL や BV ID、JSON のバッチマニフェストを受け付けます。
指定したパートを取得して時間範囲で切り出し、既存録音と照合します。48 kHz のステレオ AAC を出力し、
ラウドネスとトゥルーピークを確認します。処理には 24 ビット PCM を使用し、元のファイルは保持します。
既定では一定のゲインを適用してダイナミクスを保ちます。`--normalization dynamic` を指定すると、
2 パスの動的ラウドネス正規化が有効になります。ピーク制約により目標ラウドネスに届かない場合は、
品質レポートに記録されます。

オプションの依存関係をインストールして、ローカルの音声から切り抜きを作成できます。

```bash
uv pip install --python .venv/bin/python -e ".[songcut,mcp]"
.venv/bin/blisolver songcut /path/to/source.wav --start 12 --end 200 --out out/my-song --json
```

**クラウドモデルでライブ歌詞を作成する**場合は、ローカルの `.env` または非公開の環境変数に
`DASHSCOPE_API_KEY` を設定し、[歌の切り抜きガイド](skills/blisolver-video-ingestion/references/songcut.md)
に従って非公開の S3 互換ストレージを用意してください。
`--plan` で計画を確認してから実行できます。

```bash
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --plan
.venv/bin/blisolver songcut /path/to/source.wav --backend dashscope --budget-cny 2 --out out/my-song --json
```

クラウド処理は **Filetrans による全編の文字起こし → Flash による短区間の再確認 → Omni による歌唱候補の判定
→ 単語インデックスに基づく歌詞の整理 → 会話部分の独立した確認** の順で行います。
`--title "Song title" --lookup-lyrics` で LRCLIB を検索し、`--reference-lyrics lyrics.txt` で
ローカルの参考歌詞を指定できます。時刻情報は対象の歌唱から取得します。
録音を照合する場合は `--reference-audio /path/to/existing.m4a` を複数指定できます。
`--backend whisper` はローカルの whisper.cpp を使用します。既定の `none` はモデルを呼び出さず、
音声と品質レポートを生成します。

クリップごとに `audio.m4a`、`lyrics.lrc`、`lyrics.txt`、`lyrics.json`、単語レベルの根拠データ、
`provenance.json`、`dedup.json`、`qc.json`、切り抜き用の `bundle.json` などのパスを返します。
音声のハッシュで、歌詞と実際の再生ファイルを紐付けます。同一録音が確認された場合は音声と照合結果を保持し、
文字起こしの重複を省きます。生成した歌詞と歌唱判定はいずれも**レビュー待ちの下書き**です。
アルバム、カバー画像、公開は後段で管理します。公演全体から切り抜く場合は各曲の時間範囲を指定し、
出演者の情報は出典を確認してください。

同じ `--out` を指定して再実行すると途中から再開でき、失敗したクリップは個別に報告されます。
有料リクエストの送信情報は結果の取得前に保存し、送信結果が不明な場合は確認を待ちます。
予算は設定可能な単価に基づく見積もりです。出力ルートに `STOP` ファイルを作成すると新規の有料リクエストを止められ、
送信済みの Filetrans ジョブの結果は引き続き取得できます。
MCP では `make_songcut` と `get_songcut` を使用できます。
バッチマニフェスト、引数、ストレージ、費用管理、復旧方法については
[歌の切り抜きガイド](skills/blisolver-video-ingestion/references/songcut.md) を参照してください。

## Bilibili ライブ配信の収集

`live` は配信ルームの弾幕コメント、ギフト、スーパーチャット、有料メンバーシップ「大航海」の加入イベントなどを
記録します。`events.jsonl` のイベントログと、JSON および Markdown の配信サマリーを出力します。

```bash
uv pip install --python .venv/bin/python -e ".[mcp,live]"
.venv/bin/blisolver live 21452505 --probe --json
.venv/bin/blisolver live 21452505 --duration 60 --json
```

例のルーム ID は対象のルーム ID に置き換えてください。`--wait` で配信開始を待てます。
エージェントは MCP の `probe_live_room`、`start_live_capture`、`get_live_capture`、
`get_live_events`、`stop_live_capture` を利用できます。
ジョブの状態、イベントカーソル、認証については [ライブ配信収集ガイド](skills/blisolver-video-ingestion/references/live.md)
を参照してください。

## 🌟 専用ツールが必要な理由

動画の取得条件はプラットフォームごとに異なります。

- **Bilibili** では AI 字幕の取得にログインが必要な場合があります。メディアや字幕の URL には `Referer` が求められることがあります。
- **YouTube** では、元の音声言語に対応する字幕を正しく選ぶ必要があります。

BliSolver はプラットフォーム固有の処理を Provider にまとめ、共通の形式でバンドルを出力します。

## 🛠️ 動作環境

- **Python 3.11 以上**。
- PATH 上の **ffmpeg**。yt-dlp とフレーム抽出で使用します。
- **YouTube** 用の **JavaScript ランタイム**。**deno** を推奨します。node も利用できます。PATH または一般的なインストール先から検出します。
- ローカル文字起こし用の **whisper.cpp** と GGML モデル。対応する NVIDIA または Apple Silicon 環境で高速化できます。
- オプションの画面説明には **LM Studio**、視覚モデル、対応する mmproj が必要です。文字起こしのみなら `--no-vision --no-frame-images` を指定できます。
- **プラットフォーム認証**
  - **Bilibili** は既定で **Chrome** のプロファイルを使用します。`BLISOLVER_COOKIES_BROWSER` で別のブラウザーを選択でき、
    ブラウザーのない環境で公開動画を匿名取得する場合は `none` を指定できます。認証には `SESSDATA` も使用できます。
  - **YouTube** の公開動画は既定で匿名アクセスします。年齢制限やボット検証がある動画では、オプションでブラウザープロファイルを使用できます。

## 📦 セットアップ

uv または Python 標準ライブラリを使用できます。`uv venv` で環境を作成した場合は、
`uv pip` で依存関係をインストールしてください。

```bash
git clone https://github.com/Golenspade/BliSolver.git && cd BliSolver

# uv を使う場合
uv venv .venv
uv pip install --python .venv/bin/python -e ".[mcp,frames,vision]"

# または標準ライブラリを使う場合
python3 -m venv .venv
.venv/bin/pip install -e ".[mcp,frames,vision]"

test -f .env || cp .env.example .env
.venv/bin/blisolver doctor
```

オンデマンド動画、ライブ配信、歌の切り抜きのすべてに対応する Agent Plugin 環境には、
`.[mcp,frames,vision,songcut,live]` をインストールしてください。

ローカル文字起こしには、Python の依存関係に加えて、外部実行ファイル `whisper-cli` と GGML モデルが必要です。
`doctor` は両方を確認し、モデルがない場合はダウンロード用コマンドを表示します。強制文字起こしでは URL の展開や
ジョブ作成の前に、キャッシュのない自動フォールバックでは音声のダウンロード前に確認を行います。
詳しくは [運用手順](skills/blisolver-video-ingestion/references/operational-runbook.md) を参照してください。

> LM Studio のエンドポイントとモデル、各プラットフォームの認証情報は、ローカルの非公開 `.env` に設定してください。

## 🔌 Agent Plugin として使う

このリポジトリは [Agent Plugin](https://agent-plugins.org) として利用できます。
対応クライアントはルートディレクトリから Skill と MCP サーバーを読み込めます。

```text
BliSolver/
├── AGENTS.md        # リポジトリのエージェント向け案内
├── .agents/skills/blisolver-video-ingestion -> ../../skills/blisolver-video-ingestion
├── plugin.json      # Agent Plugins 1.0.0 のマニフェスト
├── mcp.json         # stdio MCP サーバー
├── bin/blisolver-mcp
├── blisolver/       # アプリケーションのソースコード
└── skills/
    └── blisolver-video-ingestion/   # SKILL.md、references/、scripts/
```

**インストール方法はクライアントによって異なります。** リポジトリをクローンし、そのディレクトリをクライアントに登録してください。
手順は [対応クライアント](https://agent-plugins.org/compatible-clients) を参照してください。

- **依存関係をインストールしたインタープリターを使用します。** `mcp.json` は `./bin/blisolver-mcp` を起動し、
  `$BLISOLVER_PYTHON`、`$PLUGIN_DATA/venv/bin/python`、`<plugin-root>/.venv/bin/python`、
  インストール済みの `blisolver` の順に実行環境を探します。先にセットアップを済ませてください。
- **認証情報は実行環境から渡します。** `SESSDATA` と `LMSTUDIO_API_KEY` は環境変数または非公開の
  `.env` で設定してください。ブラウザーのない環境では Bilibili の公開動画を匿名で取得でき、
  ログインが必要な字幕の代わりにローカル Whisper を使用できます。

`mcp.json` は `BLISOLVER_DATA_DIR` を `${PLUGIN_DATA}` に設定します。キャッシュと成果物は
クライアントの管理するデータディレクトリに保存され、プラグインを更新しても引き続き使用できます。

### MCP プロトコルの互換性

stdio サーバーは公式 Python SDK 2.x の `MCPServer` を使用します。新しいクライアントは
MCP `2026-07-28` の自己記述型リクエストと `server/discover` を利用できます。
旧クライアントは `initialize` で MCP `2025-11-25` をネゴシエートできます。
`stateless_http` は HTTP トランスポート専用の設定です。

`extract_transcript` などの起動ツールは明示的な `job_id` を返します。ポーリングにはその ID を渡してください。
ジョブの記録と成果物は `${PLUGIN_DATA}` に保存されるため、MCP サーバーを再起動した後も取得できます。
ジョブはアプリケーションが管理し、ツール層のハンドルを使用します。

ツールのエラー（不明または期限切れのジョブを含む）は `isError: true` を返します。
ポーリングは同じ内容を構造化データと JSON テキストで返します。
取り込みジョブのハンドルは 7 日で期限切れになりますが、バンドルは引き続き利用できます。
プローブ、ジョブの開始、ポーリングにはレート制限があります。
制限、互換性、オフラインテストについては [MCP 契約](skills/blisolver-video-ingestion/references/mcp-contract.md)
を参照してください。

## 🚀 基本的な使い方

```bash
blisolver ingest <url> [options]
blisolver probe  <url>
blisolver doctor [--json]
blisolver mcp
```

### 取り込みオプション

| フラグ | 説明 |
|---|---|
| `--part N` | 処理するパートを指定する。番号は 1 から開始 |
| `--all-parts` | Bilibili 動画の全パートを処理する |
| `--force-whisper` | ローカル ASR で文字起こしする |
| `--lang CODE` | 元の音声言語を指定する。プラットフォームごとの動作は [CLI 契約](skills/blisolver-video-ingestion/references/cli-contract.md) を参照 |
| `--robust` | `condition_on_previous_text` を無効化する。文字起こしの繰り返しが起きる場合に利用できる |
| `--no-vision` | フレームの抽出と画面説明を省く |
| `--dedup-threshold N` | 近似フレームをまとめる pHash ハミング距離のしきい値。既定は 10 |
| `--no-frame-images` | PNG の出力を省き、画面説明を残す |
| `--ocr` / `--force-ocr` | 焼き付け字幕を抽出して独立したタイムラインに記録する |
| `--danmaku` | 設定済みのモデルを使って Bilibili の弾幕トラックを取得する |
| `--interactions` | Bilibili の投票・評価のインタラクションを取得する |

### 🔍 オンデマンド動画の事前確認

`probe` は動画 URL または完全な BV ID を受け取り、1 行の JSON `ProbeResult` を stdout に出力します。
タイトル、投稿者、再生時間、パート、`original_language`、`available_subtitles` を確認し、
取り込み前に作業量を見積もれます。

`status`、`subtitle_status`、`warnings` も確認してください。
字幕へのアクセスに失敗して `partial` が返った場合も、メタデータは保持されます。字幕の有無は別途確認が必要です。
HTTP 403、412、429 が返った場合は、リクエストを一旦止めてアクセス条件を確認してください。

[知識系動画と Vlog の候補 10 本](docs/testing/video-bucket-20260905.md) を使って段階的に検証できます。

## 📖 出力形式

オンデマンド動画の出力先は既定で `out/<sanitized_title> [<id>-p<part>]/` です。

- `bundle.md`：Atlas が取り込む出典情報、文字起こし、画面説明。
- `bundle.json`：[PROTOCOL.md](PROTOCOL.md) に沿った構造化データ。
- `frames/`：確認用の PNG 画像が入るオプションのディレクトリ。

### 字幕の選択

- **Bilibili** は品質チェックを通った手動字幕やプラットフォーム字幕を優先し、必要に応じて Whisper に切り替えます。
  再利用した自動字幕には `auto-sub` を付けます。翻訳トラックを採用した場合は、出力言語と出典情報を確認してください。
- **YouTube** の取得順は `human-sub > auto-sub > whisper` です。元の音声言語に合った手動字幕を優先します。
