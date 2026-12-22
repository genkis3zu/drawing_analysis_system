# A4図面解析システム

OpenAIの画像入力対応モデルを使って、A4サイズ（210×297mm）の技術図面から部品番号・材質・寸法などを抽出し、Excelに出力するシステムです。日本語の技術図面を対象にしています。

## 主な機能

- **図面解析**: 図面画像をAIに送信し、フィールドごとの値と信頼度を取得
- **Web UI**: Streamlitでアップロード → 解析 → 値の修正 → Excelダウンロード
- **バッチ処理**: ディレクトリ内の図面を並列で一括解析し、Excelレポートを作成
- **A4検証**: 画像サイズとDPIからA4（±2mm）かどうかを判定（縦・横）
- **解析履歴**: 結果をSQLiteに保存

## クイックスタート

### 1. インストール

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

`config.yaml` の `openai.api_key` や、Web UIの「システム設定」ページでも設定できます。詳しくは [docs/api-setup-guide.md](docs/api-setup-guide.md) を参照してください。

### 3. 初期化と確認

```bash
python main.py setup     # ディレクトリ・設定ファイル・データベースを作成（初回のみ）
python main.py status    # APIキー・モデル・依存パッケージの状態を確認
```

### 4. 起動

```bash
python main.py ui                    # Web UI（http://localhost:8501）
python main.py ui --port 8600        # ポートを変える場合
```

## 使い方

### Web UI

1. 「図面解析」ページで図面をアップロードして「解析開始」
2. 抽出結果の表で値を確認し、必要なら直接修正して「修正を反映」
3. 「Excelでダウンロード」でレポートを取得

### バッチ処理

```bash
python main.py batch                                   # config.yaml の入力・出力ディレクトリを使用
python main.py batch --input data/input --output data/output
```

入力ディレクトリ直下の対応ファイルを並列で解析し、出力ディレクトリに `batch_report_日時.xlsx` を作成します。失敗したファイルは設定回数だけリトライし、最後にエラー一覧を表示します。Web UIの「バッチ処理」ページからも実行できます。

### プログラムから使う

```python
from src.core.agent import create_agent_from_config
from src.utils.config import SystemConfig

agent = create_agent_from_config(SystemConfig())
result = agent.analyze_drawing("data/samples/drawing.png")

for name, field in result.extracted_data.items():
    print(name, field.value, f"{field.confidence:.0%}")
```

クラスごとの詳細は [docs/api_reference.md](docs/api_reference.md) を参照してください。

## 対応ファイル形式

| 形式 | 拡張子 | 備考 |
|------|--------|------|
| PNG | .png | 推奨 |
| JPEG | .jpg, .jpeg | |
| TIFF | .tif, .tiff | 1ページ目を解析 |
| PDF | .pdf | 1ページ目を解析。Popplerが必要 |

どの形式もPNG（大きい場合はJPEG）に変換し、長辺が `image_processing.max_upload_edge_px` を超える場合は縮小してから送信します。300DPI・A4サイズのスキャンを推奨します。

## 設定

`config.yaml`（初回起動時に自動作成。`config.yaml.example` も参照）で設定します。`${環境変数名:-デフォルト値}` の形式で環境変数を参照できます。別のファイルを使う場合は `python main.py --config path/to/config.yaml <コマンド>` で指定します。

```yaml
openai:
  model: "gpt-5.5"          # 画像入力に対応したOpenAIのモデルID
  max_tokens: 8000          # 出力トークン上限（推論トークンを含む）
  image_detail: "high"      # low / high / auto / original

extraction:
  confidence_threshold: 0.7 # これ未満のフィールドをUIで警告表示
  default_fields:           # 必ず抽出するフィールド
    - "部品番号"
    - "材質"
    - "寸法"

processing:
  max_workers: 4            # バッチ処理の並列数（APIのレート制限に合わせて調整）
  retry_attempts: 3         # 失敗時のリトライ回数
```

モデルを変える場合は `openai.model` を書き換えるだけです。利用可能なモデルと料金は[OpenAIのモデル一覧](https://platform.openai.com/docs/models)で確認してください。

## トラブルシューティング

| 症状 | 対処 |
|------|------|
| `OpenAI APIキーが設定されていません` | 環境変数 `OPENAI_API_KEY` または `config.yaml` を設定 |
| モデルが見つからない（404） | `openai.model` のモデルIDと、アカウントでの利用可否を確認。UIの「API接続テスト」で確認可能 |
| `出力トークン上限で打ち切られました` | `openai.max_tokens` を増やす |
| PDFが読み込めない | Popplerをインストールし、`pdftoppm` にパスを通す |
| レート制限エラーが多い | `processing.max_workers` を下げる |

CLIのログは `logs/drawing_analysis.log` に出力されます。詳細ログは `python main.py --verbose <コマンド>` で有効になります。

## 開発

```bash
pytest                                  # 全テスト
pytest --cov=src --cov-report=html      # カバレッジ付き
pytest tests/unit/test_agent.py -v      # 個別実行
```

テストはOpenAI APIを呼び出しません（APIクライアントを差し替えて検証しています）。

### 構成

```
main.py                    # CLI（ui / batch / setup / status / test）
src/
  core/agent.py            # 図面解析エージェント（OpenAI API呼び出し・結果の正規化）
  models/                  # 解析結果・図面・テンプレートのデータモデル
  utils/
    config.py              # 設定管理（環境変数展開、APIキー、モデル）
    image_processor.py     # A4判定・送信用画像の作成
    batch_processor.py     # 並列バッチ処理
    excel_manager.py       # Excel出力
    database.py            # SQLite（解析履歴・テンプレート）
  ui/
    streamlit_app.py       # Web UIのエントリーポイント
    views/                 # 各ページ（図面解析・バッチ処理・テンプレート管理・システム設定）
tests/unit/                # ユニットテスト
docs/                      # API仕様書・APIキー設定ガイド
```

## 既知の制限

- 抽出精度は図面の品質とモデルに依存します。信頼度の低いフィールドは必ず目視で確認してください
- 複数ページのPDF・TIFFは1ページ目のみ解析します
- テンプレートによる図面マッチングは簡易的な実装です

## ライセンス

[MIT License](LICENSE)
