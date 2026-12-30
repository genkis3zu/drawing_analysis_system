# CLAUDE.md

Claude Code (claude.ai/code) 向けの開発ガイドライン。A4図面解析システムの開発規約、アーキテクチャ、TDDガイドラインをまとめています。

## プロジェクト概要

A4図面解析システム - OpenAIの画像入力対応モデルを使用してA4サイズ（210×297mm）の技術図面からデータを抽出し、「1図面 = 1行」の一覧表（Excel / CSV）にまとめるシステム。日本語技術図面に特化。

利用の流れ: 抽出フィールドを定義 → 図面をまとめてアップロード → 一覧表で確認 → 図面と並べて要確認の値を修正 → Excel/CSVで出力。

### 主要な目的
- 手動データ入力の非効率性を解決（15-20分の作業を数十秒に短縮）
- 図面解析の専門知識依存性を削減
- データの一貫性と品質を向上（目標精度80%以上）
- 図面のデジタル変換を促進

## 主要コマンド

Windowsでは `python` の代わりに `py` を使用。

### アプリケーション実行
```bash
# Web UI起動（推奨）
python main.py ui

# バッチ処理
python main.py batch
python main.py batch --input data/input --output data/output

# システムセットアップ（初回のみ）
python main.py setup

# システム状態確認（APIキー・モデル・依存関係）
python main.py status

# 詳細ログ出力
python main.py --verbose ui

# Dockerで起動（設定・データ・履歴・ログはホスト側のフォルダに保存）
OPENAI_API_KEY="sk-..." docker compose up -d
```

設定ファイルは `--config`、なければ環境変数 `DRAWING_ANALYSIS_CONFIG`、それもなければ `config.yaml` を使う。

### テスト実行
```bash
# 全テスト実行
pytest

# カバレッジレポート付き
pytest --cov=src --cov-report=html

# 特定のテストのみ
pytest tests/unit/test_agent.py -v

# 画面のテストのみ
pytest tests/ui
```

### 開発環境セットアップ
```bash
pip install -r requirements.txt

# OpenAI APIキー設定（環境変数を推奨。config.yaml の openai.api_key でも可）
export OPENAI_API_KEY="sk-..."
```

PDF入力にはPoppler（`pdftoppm`）が別途必要。

## アーキテクチャ

### レイヤードアーキテクチャ
```
[UI層] - Streamlitベースのユーザーインターフェース
   ↓
[アプリケーション層] - ビジネスロジックとワークフロー管理
   ↓
[サービス層] - 図面解析、データ処理、Excel出力などの主要機能
   ↓
[インフラ層] - データベース、ファイルシステム、外部API連携
```

### 主要コンポーネント

1. **main.py** - CLIインターフェース（ui, batch, setup, status, test）
2. **src/core/agent.py** - 図面解析エンジン（OpenAI API呼び出し、応答の解釈・正規化）
3. **src/utils/config.py** - 設定管理（環境変数展開、APIキー、モデル名、抽出フィールドとヒント）
4. **src/utils/image_processor.py** - A4判定、複数ページ（PDF・TIFF）の読み込み、送信用画像の作成
5. **src/utils/batch_processor.py** - 並列バッチ処理（`run()` で実行〜Excel保存、`create_batch_processor()` で設定から作成）
6. **src/utils/ledger.py** - 図面×フィールドの一覧表（UI・Excel・CSVで共通）
7. **src/utils/excel_manager.py** - Excel出力管理（一覧・サマリー・詳細シート）
8. **src/utils/database.py** - SQLite（解析履歴の保存・修正・削除、修正例の取得）
9. **src/ui/streamlit_app.py** - Web UIのエントリーポイント（`st.navigation` でページ構成）
10. **src/ui/result_views.py** - 結果の一覧・フィールド別の精度・図面と並べた確認画面・ダウンロード（各ページ共通）
11. **src/ui/views/** - 各ページ（analysis, batch, history, settings）
12. **src/models/** - データモデル（analysis_result, drawing）
13. **Dockerfile / docker-compose.yml** - コンテナでの実行（設定・データ・履歴・ログはボリューム）

`src/ui/` に `pages/` という名前のディレクトリを作らないこと（Streamlitが自動でマルチページとして検出する）。

### データフロー
1. 図面入力（Web UIアップロード → `data/uploads/` に保存、またはフォルダ一括処理）
2. ページ展開（複数ページのPDF・TIFFは1ページ = 1図面。`batch_processor.discover_drawings`）
3. A4検証（`image_processor.analyze_a4_drawing`）
4. 送信用画像の作成（`image_processor.prepare_image_for_upload`：PNGに変換、長辺を上限まで縮小）
5. AI解析（`agent._request_analysis`：Chat Completions API、Structured Outputs）
6. 応答の正規化（`agent._post_process_results`）とSQLiteへの保存
7. 一覧表示 → 図面と並べてユーザーが確認・修正 →「確認済みにする」（DBにも反映）
8. Excel / CSV出力
9. 確認結果からフィールド別の正解率を集計し、修正例を次回の解析プロンプトに反映

### 解析結果の考え方
- **要確認**: 値はあるが信頼度が `extraction.confidence_threshold` 未満のフィールド
- **未抽出**: 値が空のフィールド（図面に記載がない、または読み取れなかった）。信頼度は0
- **総合信頼度**: 値が抽出できたフィールドだけの平均（未抽出は含めない）
- **図面上の表記**（`ExtractionResult.raw_value`）: AIが値の根拠にした表記の書き写し。ユーザーが図面と照合するための情報
- **確認済み**（`ExtractionResult.is_verified`）: 人がそのまま承認、または修正した値。初めて確認したときにAIの元の値と信頼度を `original_value` / `original_confidence` に保存する。確認済みの値は信頼度1.0として扱い、要確認から外れる
- **修正あり**（`is_corrected`）: 確認済みのうち、AIの値と人が確定した値が異なるもの
- **正解率**: 確認済みのフィールドのうち修正なしの割合（`ledger.build_field_statistics`）。ヒントやモデルを変えた効果を測る指標
- **修正例**: 修正ありのフィールドを新しい順に数件、次回以降の解析プロンプトに含める（`agent._build_correction_examples`、`extraction.correction_examples` で件数指定、0で無効）
- 信頼度はAIの自己申告であり保証ではない。UIや文言で精度を保証するような表現をしない

### OpenAI API利用上の注意
- モデル名は `config.yaml` の `openai.model` で指定する（コードに直書きしない）。デフォルトは `src/utils/config.py` の `DEFAULT_MODEL`
- 出力上限は `max_completion_tokens` で送る（`max_tokens` は廃止パラメータ）。推論トークンを含むため小さくしすぎない
- 応答形式は Structured Outputs（`json_schema`、strict）。スキーマは `build_response_schema()` で定義し、strictの制約（全プロパティ必須・`additionalProperties: false`）を守る
- `temperature` / `reasoning_effort` は設定された場合のみ送る
- モデルが対応していないパラメータで400エラーになった場合は、`_create_completion()` がそのパラメータを外して（応答形式はJSONモードに下げて）再実行する
- 提供終了モデルは `RETIRED_MODELS` に追加すると、古い設定ファイルでもデフォルトモデルに置き換わる
- 解析失敗は握りつぶさず `DrawingAnalysisError` を送出する（バッチ側でリトライ・エラー集計する）

## 重要な設定

### config.yaml構造
`config.yaml` はローカル専用（`.gitignore` 済み）。雛形は `config.yaml.example`。`${VAR:-default}` で環境変数を参照できる。

```yaml
openai:
  api_key: "${OPENAI_API_KEY:-your-openai-api-key-here}"
  model: "gpt-5.5"          # 画像入力対応モデル
  max_tokens: 8000          # 出力トークン上限（推論トークンを含む）
  image_detail: "high"
  structured_output: true

extraction:
  confidence_threshold: 0.7  # 要確認とする信頼度の閾値
  correction_examples: 5     # 解析プロンプトに含める修正例の件数（0で無効）
  default_fields:            # 読み取る項目（一覧表の列順）
    - "図面番号"
    - "材質"
  field_hints:               # 項目ごとのヒント
    "図面番号": "表題欄の図番"

files:
  upload_directory: "data/uploads/"  # UIからアップロードされた図面の保存先
  max_pages_per_file: 50             # 1ファイルあたりの最大解析ページ数

processing:
  max_workers: 4  # APIレート制限に基づいて調整
  retry_attempts: 3
```

### ディレクトリ構造
```
data/
  input/           # フォルダ一括処理の入力図面
  output/          # フォルダ一括処理のExcelレポート
  uploads/         # Web UIからアップロードされた図面（履歴の確認用に保持）
  samples/         # テスト用サンプルA4図面
database/
  drawing_analysis.db  # 解析履歴のSQLiteデータベース（実行時に自動作成）
logs/
  drawing_analysis.log  # アプリケーションログ
tests/
  unit/            # ユニットテスト
  ui/              # 画面のテスト（StreamlitのAppTest）
  conftest.py      # pytest設定
```

## 開発規約とコーディングスタンダード

### Python開発規約
```python
# ファイル構成
- 1ファイル1クラスを原則とする
- ファイル名はスネークケース: image_processor.py
- クラス名はパスカルケース: A4ImageProcessor
- 関数名・変数名はスネークケース: analyze_drawing()

# インポート順序
1. 標準ライブラリ
2. サードパーティライブラリ
3. ローカルモジュール
（各グループ内はアルファベット順）

# ドキュメント文字列
- すべてのクラス・関数にdocstringを記述
- Google Styleまたはnumpy Styleを使用
- 日本語での記述を推奨
```

- Type hintsの必須使用
- Black/isortによるフォーマット
- pytest + coverage の使用

### 型ヒントの使用
```python
from typing import Optional

def analyze_drawing(
    self,
    image_path: str,
    request: Optional[DrawingAnalysisRequest] = None
) -> AnalysisResult:
    """図面を解析してデータを抽出する

    Args:
        image_path: 解析する図面のパス
        request: 解析リクエストの詳細設定

    Returns:
        AnalysisResult: 抽出されたデータと解析メトリクス
    """
```

### エラーハンドリング
```python
# 具体的な例外を使用
try:
    result = agent.analyze_drawing(image_path)
except FileNotFoundError:
    logger.error(f"図面ファイルが見つかりません: {image_path}")
    raise
except DrawingAnalysisError as e:
    logger.warning(f"図面解析に失敗しました: {e}")
```

### 実装上の注意
- `main.py` は起動時に作業ディレクトリをプロジェクトルートへ移す。設定ファイル内の相対パスはプロジェクトルート基準、コマンドライン引数の相対パスは実行したディレクトリ基準
- データベース接続は `with database.get_connection() as connection:` で使う（コミットして必ず閉じる。例外時はロールバック）
- Excelに抽出値を書くときは `mark_as_text()` を通す（`=` で始まる値が数式にならないようにする）
- AIが返す値は `normalize_value()` で文字列にそろえる
- Streamlitの画面で、条件によって出たり消えたりする要素をタブやエクスパンダーより前に置かない。置く場合は `st.container()` で領域を常に確保する（要素の位置がずれると、次の操作で選択中のタブが先頭に戻る）
- ボタンの中に別のボタンやアップローダーを入れ子にしない（内側の操作で再描画されると外側のボタンが押されていない状態に戻り、内側が消える）
- 設定を画面の外から書き換えたとき（インポート・リセット）は `reload_with_message()` で入力欄の状態を捨てて再描画する

### 設定管理・コード品質
- 設定項目・画面の入力欄は、実際に動作に反映されるものだけを置く（効果のない項目を残さない）
- 使われなくなったコードは、テストごと削除する
- 設定値は環境変数または設定ファイルから読み込む
- magic numberは定数として定義する
- ハードコードされた値は許可しない
- DRY原則・SOLID原則に従い、依存性注入を活用する

## TDD（テスト駆動開発）ガイドライン

### TDDサイクル
- **Red**: 失敗するテストを先に書く
- **Green**: テストが通る最小限のコードを書く
- **Refactor**: コードを改善し、ハードコードを排除

### 実践ガイド
1. テストファーストアプローチを必須とする
2. テストケースは実際のビジネス要件を反映する
3. モックやスタブの使用時は実装詳細に依存しない（**存在しないメソッドをパッチしない。実在する公開の挙動を検証する**）
4. エッジケースを含む包括的なテストを作成する

### 禁止事項
- テスト値の直接的なハードコード、magic numberの使用
- 環境固有の値の埋め込み
- 一時的な回避策としてのハードコード
- テスト用の特別なコードパスの作成、プロダクションコードでのテスト専用フラグ
- テストをスキップ・無効化してグリーンにすること

### テスト構造
```
tests/
├── unit/
│   ├── test_agent.py            # 解析エージェント（APIクライアントを差し替え）
│   ├── test_config.py           # 設定管理
│   ├── test_image_processor.py  # A4判定・送信用画像
│   ├── test_batch_processor.py  # バッチ処理
│   ├── test_ledger.py           # 一覧表・確認済みと正解率・解析履歴・修正例・バックアップ
│   ├── test_excel_manager.py    # Excel出力
│   └── test_main.py             # CLIの実行ディレクトリ・アップロードの保存先
├── ui/
│   ├── conftest.py              # 画面を開く・設定・履歴のフィクスチャ
│   ├── helpers.py               # OpenAIの代役・画面の操作と読み取り
│   ├── test_app.py              # 起動・サイドバー・設定なし / APIキーなしの表示
│   ├── test_analysis_page.py    # 図面解析と、共通の結果表示（確認・修正・再解析）
│   ├── test_batch_page.py       # フォルダ一括処理
│   ├── test_history_page.py     # 解析履歴
│   └── test_settings_page.py    # 設定
└── conftest.py
```

### OpenAI APIのモック
テストから実際のAPIは呼ばない。`DrawingAnalysisAgent` の `client` 引数に代役を渡す。

```python
from types import SimpleNamespace

class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response

completions = FakeCompletions(make_response(json.dumps(payload)))
client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
agent = DrawingAnalysisAgent(api_key=None, database_path=str(tmp_path / "test.db"), client=client)

result = agent.analyze_drawing(drawing_path)
assert result.extracted_data["部品番号"].value == "A-123"
```

実装例は `tests/unit/test_agent.py` を参照。

### 画面のテスト
`tests/ui/` で、Streamlitの `AppTest` を使ってページごとに操作と表示を確認する。

- 差し替えるのは `openai.OpenAI` だけにし、解析・保存・表示は実際のコードを動かす（`fake_openai` フィクスチャ）
- ページは `open_page("history")` で開き、ボタンは `click(app, "ラベルの一部")` で押す（無効なボタンを押すと失敗する）
- 表のセルの編集は `edit_table(app, キー, edited={行番号: {列名: 値}})` で行う
- 保存の確認は、画面の表示に加えて `saved_results(database)` / `saved_config()` で読み直した内容で行う
- `AppTest` はブラウザを使わないため、見た目・選択中のタブの維持・ファイルのダウンロードは確認できない（実際の画面で確認する）

## 開発ワークフロー

1. ビジネス要件の理解と整理
2. インターフェース設計
3. テストケース作成（先にfailさせる）
4. 最小限の実装
5. リファクタリング
6. 継続的な品質チェック
7. **必須：Git コミット＆プッシュ**

### コミット前チェック
- `flake8 --select=E9,F main.py src tests`（CIと同じ検査）
- すべてのテスト通過確認
- ハードコードの有無を確認
- UIを変更した場合は `python main.py ui` で実際に画面を操作して確認する（ユニットテストだけでは結合不具合を検出できない）

### Git コミットのタイミング
タスク完了時、エラー修正後、機能追加後、リファクタリング後、設定変更後に必ずコミットする。

### コミットメッセージ規約
```
形式: [種類] 簡潔な説明

例:
- feat: A4画像処理機能の追加
- fix: Unicode エンコーディングエラーの修正
- docs: API設定ガイドの作成
- test: A4ImageProcessorのユニットテスト追加
- refactor: ハードコード値の設定ファイル化
```

## 開発上の重要事項

### A4特化の考慮事項
- システムは210×297mm図面を期待（±2mm許容、縦・横）
- 非A4サイズでも解析は行うが、UIで警告を表示する
- A4判定に使うDPI（`image_processor._resolve_dpi`）: PDFは画像化時の標準DPI、画像は記録されたDPIが150〜600の範囲ならその値。DPIの記録がない、または72・96などソフトウェアの既定値の場合は実寸が分からないため、長辺をA4の長辺とみなした解像度を推定する（＝縦横比で判定する）
- 複数ページのPDF・TIFFは1ページを1図面として扱う（`AnalysisResult.drawing_name` はページ番号付き）

### 日本語技術用語の最適化
- 部品番号、材質、寸法などの標準用語
- プロンプトで日本語認識を強化（`agent.py` の `base_prompt`）
- 信頼度スコアで精度を監視

### APIレート制限の管理
- バッチ処理の並列数は `processing.max_workers` で調整
- 失敗時は `processing.retry_attempts` 回までリトライ

## 一般的な開発タスク

### 新しい抽出フィールドの追加
- 利用者: Web UIの「設定 → 抽出フィールド」で追加（コード変更は不要）
- デフォルト値を変える場合: `src/utils/config.py` の `DEFAULT_CONFIG['extraction']` と `config.yaml.example`

### 解析プロンプトの修正
- `src/core/agent.py` の `base_prompt`（共通ルール）と `_build_prompt()`（フィールド一覧の組み立て）
- 出力形式を変える場合は `build_response_schema()`、`base_prompt` 内の出力形式の説明、`collect_raw_fields()` を合わせて修正
- 実際の図面で確認する（ユニットテストはAPIを呼ばないため、プロンプトの良し悪しは検証できない）

### モデルの変更
- `config.yaml` の `openai.model` を変更（Web UIの「設定 → API設定」でも可）
- UIの「API接続テスト」でモデルが利用可能か確認

## トラブルシューティング

1. **ModuleNotFoundError** - `pip install -r requirements.txt` を実行
2. **OpenAI API エラー** - `python main.py status` でAPIキーとモデルを確認。レート制限時は `max_workers` を下げる
3. **応答が途中で打ち切られる** - `openai.max_tokens` を増やす
4. **画像処理エラー** - 入力形式を確認（PNG推奨）。PDFはPopplerが必要
