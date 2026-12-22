# CLAUDE.md

Claude Code (claude.ai/code) 向けの開発ガイドライン。A4図面解析システムの開発規約、アーキテクチャ、TDDガイドラインをまとめています。

## プロジェクト概要

A4図面解析システム - OpenAIの画像入力対応モデルを使用してA4サイズ（210×297mm）の技術図面からデータを抽出し、Excelに出力するシステム。日本語技術図面に特化。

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
```

### テスト実行
```bash
# 全テスト実行
pytest

# カバレッジレポート付き
pytest --cov=src --cov-report=html

# 特定のテストのみ
pytest tests/unit/test_agent.py -v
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
3. **src/utils/config.py** - 設定管理（環境変数展開、APIキー、モデル名）
4. **src/utils/image_processor.py** - A4判定と送信用画像の作成
5. **src/utils/batch_processor.py** - 並列バッチ処理（`run()` で実行〜Excel保存）
6. **src/utils/excel_manager.py** - Excel出力管理
7. **src/utils/database.py** - SQLite（解析履歴・テンプレート）
8. **src/ui/streamlit_app.py** - Web UIのエントリーポイント
9. **src/ui/views/** - 各ページ（analysis, batch, templates, settings）
10. **src/models/** - データモデル（analysis_result, drawing, template）

`src/ui/` に `pages/` という名前のディレクトリを作らないこと（Streamlitが自動でマルチページとして検出し、サイドバーに空ページが並ぶ）。

### データフロー
1. 図面入力（Web UIアップロードまたはバッチディレクトリ）
2. A4検証（`image_processor.analyze_a4_drawing`）
3. 送信用画像の作成（`image_processor.prepare_image_for_upload`：PDF/TIFFをPNGに変換、長辺を上限まで縮小）
4. AI解析（`agent._request_analysis`：Chat Completions API、JSONモード）
5. 応答の正規化と信頼度スコアリング（`agent._post_process_results`）
6. ユーザーレビュー/修正
7. Excel出力

### OpenAI API利用上の注意
- モデル名は `config.yaml` の `openai.model` で指定する（コードに直書きしない）。デフォルトは `src/utils/config.py` の `DEFAULT_MODEL`
- 出力上限は `max_completion_tokens` で送る（`max_tokens` は廃止パラメータ）。推論トークンを含むため小さくしすぎない
- `temperature` は設定された場合のみ送る（推論モデルはデフォルト値以外を拒否する）
- 提供終了モデルは `RETIRED_MODELS` に追加すると、古い設定ファイルでもデフォルトモデルに置き換わる
- 解析失敗は握りつぶさず `DrawingAnalysisError` を送出する（バッチ側でリトライ・エラー集計する）

## 重要な設定

### config.yaml構造
`config.yaml` はローカル専用（`.gitignore` 済み）。雛形は `config.yaml.example`。`${VAR:-default}` で環境変数を参照できる。

```yaml
openai:
  api_key: "${OPENAI_API_KEY:-your-openai-api-key-here}"
  model: "gpt-5.5"        # 画像入力対応モデル
  max_tokens: 8000        # 出力トークン上限（推論トークンを含む）
  image_detail: "high"

image_processing:
  target_dpi: 300
  max_upload_edge_px: 4096  # AIへ送信する画像の長辺上限

extraction:
  confidence_threshold: 0.7  # データ検証の閾値
  default_fields:
    - "部品番号"
    - "材質"
    - "寸法"

processing:
  batch_size: 10
  max_workers: 4  # APIレート制限に基づいて調整
  retry_attempts: 3
```

### ディレクトリ構造
```
data/
  input/           # バッチ処理用入力図面
  output/          # 解析結果（バッチのExcelレポート）
  excel_output/    # Excel出力
  samples/         # テスト用サンプルA4図面
database/
  drawing_analysis.db  # 結果とテンプレートのSQLiteデータベース（実行時に自動作成）
logs/
  drawing_analysis.log  # アプリケーションログ
tests/
  unit/            # ユニットテスト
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

### 設定管理・コード品質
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
│   ├── test_excel_manager.py    # Excel出力
│   └── test_streamlit_app.py    # UIロジック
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

## 開発ワークフロー

1. ビジネス要件の理解と整理
2. インターフェース設計
3. テストケース作成（先にfailさせる）
4. 最小限の実装
5. リファクタリング
6. 継続的な品質チェック
7. **必須：Git コミット＆プッシュ**

### コミット前チェック
- linter/formatter実行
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
- DPIはメタデータから取得し、なければ300DPIとして扱う

### 日本語技術用語の最適化
- 部品番号、材質、寸法などの標準用語
- プロンプトで日本語認識を強化（`agent.py` の `base_prompt`）
- 信頼度スコアで精度を監視

### APIレート制限の管理
- バッチ処理の並列数は `processing.max_workers` で調整
- 失敗時は `processing.retry_attempts` 回までリトライ

## 一般的な開発タスク

### 新しい抽出フィールドの追加
1. `config.yaml` の `extraction.default_fields` に追加（必ず抽出したい場合）
2. 必要なら `src/core/agent.py` の `base_prompt` を修正
3. **テストを先に書く（TDD）**

### 解析プロンプトの修正
- `src/core/agent.py` の `base_prompt`（共通）と `_analyze_without_template()` / `_analyze_with_template()`
- `data/samples/` のサンプル図面でテスト
- 出力形式を変える場合は `_post_process_results()` の正規化も合わせて修正

### モデルの変更
- `config.yaml` の `openai.model` を変更（Web UIの「システム設定」でも可）
- UIの「API接続テスト」でモデルが利用可能か確認

## トラブルシューティング

1. **ModuleNotFoundError** - `pip install -r requirements.txt` を実行
2. **OpenAI API エラー** - `python main.py status` でAPIキーとモデルを確認。レート制限時は `max_workers` を下げる
3. **応答が途中で打ち切られる** - `openai.max_tokens` を増やす
4. **画像処理エラー** - 入力形式を確認（PNG推奨）。PDFはPopplerが必要
