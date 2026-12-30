# A4図面解析システム

OpenAIの画像入力対応モデルを使って、A4サイズ（210×297mm）の技術図面から部品番号・材質・寸法などを読み取り、「1図面 = 1行」の一覧表（Excel / CSV）にまとめるシステムです。日本語の技術図面を対象にしています。

## できること

- **まとめて解析**: 複数の図面（PNG / JPEG / TIFF / PDF）をアップロードして一括解析。複数ページのPDF・TIFFは1ページを1図面として扱います
- **抽出フィールドを自由に定義**: 読み取る項目と、そのヒント（表題欄のどこにあるか等）を画面から設定
- **図面と並べて確認・修正**: 図面画像の横に抽出結果を表示。AIが根拠にした「図面上の表記」と信頼度を見ながら、値をその場で修正
- **精度を測って改善**: 確認済みにした図面から、フィールドごとの正解率を集計。ヒントを直して再解析し、効果を確かめられます
- **修正を次に活かす**: 人が直した読み間違いを、次回以降の解析時にAIへ伝えます
- **一覧表で出力**: 図面×フィールドの一覧をExcel（低信頼度セルを色付け）とCSVでダウンロード
- **解析履歴**: 過去の結果をSQLiteに保存し、あとから確認・修正・再出力
- **フォルダ一括処理**: CLIまたはUIから、フォルダ内の図面を並列で解析

## クイックスタート

### 1. インストール

Python 3.11以上が必要です。

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

PDFを解析する場合は [Poppler](https://poppler.freedesktop.org/)（`pdftoppm` コマンド）が別途必要です。

### 2. APIキーの設定

環境変数 `OPENAI_API_KEY` を設定します（推奨）。

```bash
export OPENAI_API_KEY="sk-..."
```

`config.yaml` の `openai.api_key` や、Web UIの「設定」ページでも設定できます。詳しくは [docs/api-setup-guide.md](docs/api-setup-guide.md) を参照してください。

### 3. 起動

```bash
python main.py ui                    # Web UI（http://localhost:8501）
python main.py ui --port 8600        # ポートを変える場合
python main.py status                # APIキー・モデル・依存パッケージの状態を確認
```

### Dockerで起動する場合

PythonやPopplerをインストールせずに使えます。

```bash
OPENAI_API_KEY="sk-..." docker compose up -d      # http://localhost:8501
```

設定（`config/`）、図面と出力（`data/`）、解析履歴（`database/`）、ログ（`logs/`）は、ホスト側のフォルダに保存されます。APIキーを環境変数で渡さない場合は、起動後に「設定」ページから保存できます。

## 使い方

### Web UI

1. **設定 → 抽出フィールド** で、読み取りたい項目を定義する（初期値: 図面番号、部品番号、製品名、材質、寸法、表面処理、精度、重量）
2. **図面解析** で図面をアップロードして「解析開始」
3. 一覧表で結果を確認する。「要確認」（信頼度が閾値未満）のフィールドは、下の確認画面で図面と見比べて修正する
4. 図面を見終えたら「確認済みにする」を押す（編集中の修正も一緒に保存されます）
5. **Excel / CSVでダウンロード**

過去の結果は **解析履歴** ページで確認・修正・再出力できます。アップロードした図面は `data/uploads/` に保存され、履歴から図面を見返すのに使われます。

### 精度の確認と改善

「確認済みにする」を押した図面は、AIが返していた値と人が確定した値の両方を記録します。これを使って次のことができます。

- **フィールド別の精度**: 一覧表の下の「📈 フィールド別の精度」に、フィールドごとの正解率（確認済みのうちAIの値を修正せずに済んだ割合）が出ます。解析履歴ページで見ると、これまでの全図面での値になります
- **ヒントの調整**: 正解率の低いフィールドは「設定 → 抽出フィールド」でヒントを具体的に書き、確認画面の「再解析」でその図面を解析し直して結果を比べます（再解析の結果は新しい履歴として追加されます）
- **修正例の反映**: 人が直した内容（例:「SUS３０４」→「SUS304」）は、直近の数件が次回以降の解析時にAIへ伝えられます。件数は「設定 → 詳細設定」で変更でき、0にすると無効になります

### フォルダ一括処理（CLI）

```bash
python main.py batch                                   # config.yaml の入力・出力ディレクトリを使用
python main.py batch --input data/input --output data/output
```

入力ディレクトリ直下の対応ファイルを並列で解析し、出力ディレクトリに `batch_report_日時.xlsx` を作成します。失敗した図面は設定回数だけリトライし、最後にエラー一覧を表示します。Web UIの「フォルダ一括処理」ページからも実行できます。

### Excelレポートの構成

| シート | 内容 |
|--------|------|
| 一覧 | 1図面 = 1行、1フィールド = 1列。信頼度が閾値未満のセルを色付け。「要確認」「未抽出」のフィールド名と、確認済みの印を表示 |
| サマリー | 図面ごとの信頼度と抽出フィールド数 |
| 詳細_N | 図面ごとの抽出値・信頼度・図面上の表記 |

### プログラムから使う

```python
from src.core.agent import create_agent_from_config
from src.utils.config import SystemConfig

agent = create_agent_from_config(SystemConfig())
result = agent.analyze_drawing("data/samples/drawing.pdf", page=1)

for name, field in result.extracted_data.items():
    print(name, field.value, f"{field.confidence:.0%}", field.raw_value)
```

クラスごとの詳細は [docs/api_reference.md](docs/api_reference.md) を参照してください。

## 対応ファイル形式

| 形式 | 拡張子 | 備考 |
|------|--------|------|
| PNG | .png | 推奨 |
| JPEG | .jpg, .jpeg | |
| TIFF | .tif, .tiff | 複数ページ対応（1ページ = 1図面） |
| PDF | .pdf | 複数ページ対応（1ページ = 1図面）。Popplerが必要 |

どの形式もPNG（大きい場合はJPEG）に変換し、長辺が `image_processing.max_upload_edge_px` を超える場合は縮小してから送信します。300DPI・A4サイズのスキャンを推奨します。

A4かどうかの判定は、解像度（DPI）が記録されているスキャン画像とPDFでは実寸（210×297mm、±2mm）で、DPIの記録がない画像では縦横比で行います。A4と判定できない図面も解析はされ、確認画面に注意が表示されます。

1ページごとにAPIを1回呼び出します。想定外の課金を防ぐため、1ファイルあたりの解析ページ数には上限（`files.max_pages_per_file`、初期値50）があります。

## 設定

`config.yaml`（初回起動時に自動作成。`config.yaml.example` も参照）で設定します。主な項目はWeb UIの「設定」ページからも変更できます。別のファイルを使う場合は `python main.py --config path/to/config.yaml <コマンド>` で指定します。

```yaml
openai:
  model: "gpt-5.5"            # 画像入力に対応したOpenAIのモデルID
  max_tokens: 8000            # 出力トークン上限（推論トークンを含む）
  image_detail: "high"        # low / high / auto / original
  structured_output: true     # JSONスキーマに準拠した応答を使う

extraction:
  confidence_threshold: 0.7   # これ未満のフィールドを「要確認」として表示
  correction_examples: 5      # 次回以降の解析に反映する修正例の件数（0で無効）
  default_fields:             # 読み取る項目（この順が一覧表の列順）
    - "図面番号"
    - "材質"
  field_hints:                # 項目ごとのヒント（省略可）
    "図面番号": "表題欄の図番"

processing:
  max_workers: 4              # 並列解析数（APIのレート制限に合わせて調整）
  retry_attempts: 3           # 失敗時のリトライ回数
```

モデルを変える場合は `openai.model` を書き換えるだけです。利用可能なモデルと料金は[OpenAIのモデル一覧](https://platform.openai.com/docs/models)で確認してください。モデルがStructured Outputsや一部のパラメータに対応していない場合は、自動的に外して再実行します。

## トラブルシューティング

| 症状 | 対処 |
|------|------|
| `OpenAI APIキーが設定されていません` | 環境変数 `OPENAI_API_KEY` または `config.yaml` を設定 |
| モデルが見つからない（404） | `openai.model` のモデルIDと、アカウントでの利用可否を確認。「設定 → API設定 → API接続テスト」で確認可能 |
| `出力トークン上限で打ち切られました` | `openai.max_tokens` を増やす |
| PDFが読み込めない | Popplerをインストールし、`pdftoppm` にパスを通す |
| レート制限エラーが多い | `processing.max_workers` を下げる |
| 値が抜ける・別の項目と取り違える | 「設定 → 抽出フィールド」でヒントを具体的に書く（例:「表題欄の右下、"材質"の欄」） |

ログは `logs/drawing_analysis.log` に出力されます。詳細ログは `python main.py --verbose <コマンド>` で有効になります。

`config.yaml` 内の `data/` や `database/` などの相対パスは、どのディレクトリから実行してもプロジェクトのフォルダを基準に解釈されます。

### 設定とデータのバックアップ

- **設定**: 「設定 → 詳細設定」で、設定のエクスポート（APIキーは含みません）・インポート・初期値へのリセットができます
- **解析履歴**: 「設定 → データベース管理」でバックアップを作成できます（保存先は `database.backup_path`、初期値は `database/backups/`）。古い解析履歴の削除も同じ画面から行えます

## 開発

```bash
pytest                                  # 全テスト
pytest --cov=src --cov-report=html      # カバレッジ付き
pytest tests/unit/test_agent.py -v      # 個別実行
pytest tests/ui                         # 画面のテストのみ
```

テストはOpenAI APIを呼び出しません（APIクライアントを差し替えて検証しています）。プッシュ・プルリクエスト時にGitHub Actionsで、同じテストとDockerイメージのビルド・起動確認が実行されます。

### 構成

```
main.py                    # CLI（ui / batch / setup / status / test）
src/
  core/agent.py            # 図面解析エージェント（OpenAI API呼び出し・結果の正規化）
  models/                  # 解析結果・図面のデータモデル
  utils/
    config.py              # 設定管理（環境変数展開、APIキー、モデル、抽出フィールド）
    image_processor.py     # A4判定・複数ページの読み込み・送信用画像の作成
    batch_processor.py     # 並列バッチ処理
    ledger.py              # 図面×フィールドの一覧表（CSV出力）
    excel_manager.py       # Excel出力
    database.py            # SQLite（解析履歴・修正例）
  ui/
    streamlit_app.py       # Web UIのエントリーポイント（ページ構成）
    result_views.py        # 結果の一覧・精度表示・確認画面・ダウンロード（各ページ共通）
    views/                 # 各ページ（図面解析・フォルダ一括処理・解析履歴・設定）
tests/unit/                # ユニットテスト
tests/ui/                  # 画面のテスト（ページごとに操作と表示を確認）
docs/                      # API仕様書・APIキー設定ガイド
Dockerfile, docker-compose.yml
```

## 既知の制限

- 抽出精度は図面の品質とモデルに依存します。信頼度はAIの自己申告であり、高くても誤りはありえます。重要な値は必ず図面と見比べて確認してください
- 修正例の反映は、読み間違いの傾向をAIに伝える補助的な仕組みです。効果は図面やモデルによって異なるため、フィールド別の精度で確認してください
- 図面内の位置（どこに書かれているか）は座標ではなく「図面上の表記」の書き写しで示します
- Web UIは1人で使う前提です（ログイン機能や同時利用時の排他制御はありません）
- CSVをExcelで開くと、先頭の0（例: 00123）や「+0.1」のような値が数値に変換されることがあります。表記をそのまま保ちたい場合はExcel出力を使ってください

## ライセンス

[MIT License](LICENSE)
