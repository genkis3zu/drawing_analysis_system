# API仕様書

A4図面解析システムのAPI仕様書です。

## 📋 目次

- [図面解析API](#図面解析api)
- [一覧表（台帳）API](#一覧表台帳api)
- [解析履歴API](#解析履歴api)
- [Excel管理API](#excel管理api)
- [バッチ処理API](#バッチ処理api)  
- [Streamlit WebUI API](#streamlit-webui-api)
- [共通データモデル](#共通データモデル)
- [エラーハンドリング](#エラーハンドリング)

## 図面解析API

### DrawingAnalysisAgent クラス

図面画像をOpenAIの画像入力対応モデルに送信し、抽出結果を返すクラス。

#### 作成

通常は設定ファイルから作成します。モデル名・出力トークン上限などは `config.yaml` の `openai` セクションで指定します。

```python
from src.core.agent import create_agent_from_config
from src.utils.config import SystemConfig

config = SystemConfig()              # config.yaml（または環境変数 DRAWING_ANALYSIS_CONFIG のパス）
agent = create_agent_from_config(config)
```

APIキーは環境変数 `OPENAI_API_KEY`（優先）または `config.yaml` の `openai.api_key` から読み込みます。未設定の場合は `ValueError` になります。

#### analyze_drawing()

```python
def analyze_drawing(
    self,
    image_path: str,
    request: Optional[DrawingAnalysisRequest] = None,
    page: int = 1,
    **options
) -> AnalysisResult
```

**パラメータ:**
- `image_path`: 図面ファイルのパス（PNG / JPEG / TIFF / PDF）
- `request`: 解析リクエストの詳細設定（省略時は図面から自動作成）
- `page`: 解析するページ番号（1始まり。複数ページのPDF・TIFF用）

**戻り値:**
- `AnalysisResult`: 抽出データ・信頼度・処理メトリクス（API呼び出し回数、使用トークン数）
  - `extracted_data[名前].value`: 抽出値（読み取れなかった場合は空文字、信頼度0）
  - `extracted_data[名前].raw_value`: 値の根拠となった図面上の表記
  - `drawing_name`: 表示用の図面名（複数ページのファイルは `name.pdf (p.2)` の形式）
  - `confidence_score`: 値が抽出できたフィールドの信頼度の平均

設定された抽出フィールド（`extraction.default_fields`）は、AIの応答から漏れていても必ず結果に含まれます。

**例外:**
- `FileNotFoundError`: 図面ファイルが存在しない
- `DrawingAnalysisError`: 画像を読み込めない、ページ番号が範囲外、APIエラー、応答をJSONとして解釈できない、出力トークン上限で応答が打ち切られた

**使用例:**

```python
from src.core.agent import DrawingAnalysisError

page_count = agent.image_processor.get_page_count("data/samples/drawings.pdf")
for page in range(1, page_count + 1):
    try:
        result = agent.analyze_drawing("data/samples/drawings.pdf", page=page)
    except DrawingAnalysisError as e:
        print(f"{page}ページ目の解析失敗: {e}")
        continue
    for name, field in result.extracted_data.items():
        print(result.drawing_name, name, field.value, f"{field.confidence:.0%}")
```

#### 応答形式

APIには Structured Outputs（`response_format` の `json_schema`、strict）でJSONスキーマを指定します。スキーマは `src/core/agent.py` の `build_response_schema()` で定義しています。モデルが対応していない場合はJSONモードに下げて自動的に再実行します（`openai.structured_output: false` で最初からJSONモードにできます）。

## 一覧表（台帳）API

`src/utils/ledger.py` は、複数の解析結果を「1図面 = 1行、1フィールド = 1列」の表にまとめます。

```python
from src.utils.ledger import build_ledger_rows, collect_field_names, ledger_to_csv

field_names = collect_field_names(results, preferred_fields=config.get_extraction_fields())
rows = build_ledger_rows(results, field_names, confidence_threshold=0.7)
csv_bytes = ledger_to_csv(rows, field_names)   # Excelで開けるBOM付きUTF-8
```

各行は、図面名・各フィールドの値・平均信頼度に加えて、次の2列を持ちます。

- `要確認`: 値はあるが信頼度が閾値未満のフィールド名
- `未抽出`: 値が空のフィールド名

## 解析履歴API

```python
from src.models.analysis_result import AnalysisResult
from src.utils.database import DatabaseManager

database = DatabaseManager(config.get_database_config()["path"])
records = database.get_analysis_results(limit=100)             # 新しい順
results = [AnalysisResult.from_record(record) for record in records]

results[0].apply_edits({"材質": "SUS316"})                     # 変更されたフィールドだけ手動修正として反映
database.update_analysis_result(
    int(results[0].result_id),
    {name: field.to_dict() for name, field in results[0].extracted_data.items()},
    results[0].confidence_score
)
database.delete_analysis_results([int(results[0].result_id)])
```

## Excel管理API

### ExcelManager クラス

Excel出力機能を提供するメインクラス。

#### 初期化

```python
from src.utils.excel_manager import ExcelManager

config = {
    "output_dir": "data/output",        # 出力ディレクトリ（必須）
    "template_dir": "data/templates",   # テンプレートディレクトリ（必須）
    "default_template": "basic.xlsx"    # デフォルトテンプレート（オプション）
}

excel_manager = ExcelManager(config)
```

#### メソッド一覧

##### export_single_result()

単一の解析結果をExcelに出力します。

```python
def export_single_result(
    self,
    analysis_result: AnalysisResult,
    output_path: Path,
    apply_confidence_coloring: bool = False,
    include_statistics: bool = False
) -> Path
```

**パラメータ:**
- `analysis_result`: 解析結果オブジェクト
- `output_path`: 出力ファイルパス
- `apply_confidence_coloring`: 信頼度による色分けを適用するか
- `include_statistics`: 統計情報シートを含めるか

**戻り値:**
- `Path`: 作成されたExcelファイルのパス

**例外:**
- `FileNotFoundError`: 出力パスの親ディレクトリが存在しない場合

**使用例:**

```python
# 基本的な使用
result_path = excel_manager.export_single_result(
    analysis_result,
    Path("output/report.xlsx")
)

# 信頼度色分け付き
result_path = excel_manager.export_single_result(
    analysis_result,
    Path("output/colored_report.xlsx"),
    apply_confidence_coloring=True,
    include_statistics=True
)
```

##### export_batch_results()

複数の解析結果をバッチでExcelに出力します。

```python
def export_batch_results(
    self,
    analysis_results: List[AnalysisResult],
    output_path: Path,
    field_names: Optional[List[str]] = None,
    confidence_threshold: float = 0.7
) -> Path
```

**パラメータ:**
- `analysis_results`: 解析結果のリスト
- `output_path`: 出力ファイルパス
- `field_names`: 一覧シートの先頭に並べるフィールド名（省略時は出現順）
- `confidence_threshold`: これ未満の信頼度のセルを要確認として色付けする閾値

**戻り値:**
- `Path`: 作成されたExcelファイルのパス

**生成されるシート:**
- `一覧`: 1図面 = 1行、1フィールド = 1列（見出し固定・フィルター付き、低信頼度セルを色付け）
- `サマリー`: 全結果の概要
- `詳細_1`, `詳細_2`, ...: 各結果の詳細（抽出値・信頼度・図面上の表記）

**使用例:**

```python
results = [result1, result2, result3]
batch_path = excel_manager.export_batch_results(
    results,
    Path("output/batch_report.xlsx")
)
```

##### export_with_template()

テンプレートを使用してExcelに出力します。

```python
def export_with_template(
    self,
    analysis_result: AnalysisResult,
    template_path: Path,
    output_path: Path
) -> Path
```

**パラメータ:**
- `analysis_result`: 解析結果オブジェクト
- `template_path`: テンプレートファイルパス
- `output_path`: 出力ファイルパス

**使用例:**

```python
template_path = excel_manager.export_with_template(
    analysis_result,
    Path("templates/custom_template.xlsx"),
    Path("output/template_result.xlsx")
)
```

## バッチ処理API

### BatchProcessor クラス

大量図面の並列処理を提供するクラス。

#### 初期化

```python
from src.utils.batch_processor import BatchProcessor

config = {
    "input_dir": "data/input",      # 入力ディレクトリ（必須）
    "output_dir": "data/output",    # 出力ディレクトリ（必須）
    "max_workers": 4,               # 最大並列実行数（デフォルト: 4）
    "batch_size": 10,               # バッチサイズ（デフォルト: 10）
    "supported_formats": [".png", ".jpg", ".jpeg"],  # 対応形式
    "retry_count": 2,               # リトライ回数（デフォルト: 2）
    "retry_wait_seconds": 1.0,      # リトライ前の待機秒数（デフォルト: 1.0）
    "max_pages_per_file": 50,       # 複数ページのPDF・TIFFで解析する最大ページ数
    "field_names": ["図面番号", "材質"],  # Excel一覧シートの先頭に並べるフィールド（省略可）
    "confidence_threshold": 0.7     # 要確認として色付けする信頼度の閾値
}

processor = BatchProcessor(config)
```

システム設定から作成する場合は `create_batch_processor(config, input_dir, output_dir)` を使用します。複数ページのPDF・TIFFは1ページを1図面として処理します。

#### メソッド一覧

##### run()

バッチ処理の実行からExcelレポートの保存までをまとめて行います（`python main.py batch` とWeb UIのバッチ処理ページはこのメソッドを使用）。

```python
def run(
    self,
    agent: DrawingAnalysisAgent,
    progress_callback: Optional[Callable[[int, int, str], None]] = None
) -> Dict[str, Any]
```

**戻り値:**

```python
{
    "total_files": 10,
    "successful_files": 9,
    "error_files": 1,
    "success_rate": 0.9,
    "average_confidence": 0.87,
    "total_time": 42.5,                 # 秒
    "file_results": [                    # ファイルごとの結果
        {"file_path": "...", "success": True, "confidence": 0.9, "field_count": 8, "error": None},
        {"file_path": "...", "success": False, "confidence": 0.0, "field_count": 0, "error": "..."}
    ],
    "errors": [{"file": "...", "error": "...", "timestamp": "..."}],
    "skipped_pages": 0,                  # 1ファイルあたりの上限を超えて解析しなかったページ数
    "report_path": "data/output/batch_report_YYYYMMDD_HHMMSS.xlsx",  # 成功0件の場合は None
    "results": [...]                     # 成功した AnalysisResult（図面名順）
}
```

##### discover_images()

入力ディレクトリから画像ファイルを検出します。

```python
def discover_images(self) -> List[Path]
```

**戻り値:**
- `List[Path]`: 検出された画像ファイルのリスト

**使用例:**

```python
image_files = processor.discover_images()
print(f"検出ファイル数: {len(image_files)}")
```

##### process_batch()

バッチ処理を実行します。

```python
def process_batch(
    self,
    agent: DrawingAnalysisAgent,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    resume_from_existing: bool = False
) -> List[Optional[AnalysisResult]]
```

**パラメータ:**
- `agent`: 図面解析エージェント
- `progress_callback`: 進捗コールバック関数 `(current, total, filename)`
- `resume_from_existing`: 既存結果から再開するか

**戻り値:**
- `List[Optional[AnalysisResult]]`: 解析結果のリスト（失敗時はNone）

**使用例:**

```python
# 基本的なバッチ処理
results = processor.process_batch(agent)

# 進捗追跡付き
def progress_callback(current, total, filename):
    print(f"進捗: {current}/{total} - {filename}")

results = processor.process_batch(
    agent,
    progress_callback=progress_callback
)
```

##### generate_statistics()

処理統計を生成します。

```python
def generate_statistics(self, results: List[Optional[AnalysisResult]]) -> Dict[str, Any]
```

**戻り値:**
- `Dict[str, Any]`: 統計情報

```python
{
    "total_files": 100,
    "successful_files": 95,
    "failed_files": 5,
    "success_rate": 0.95,
    "average_confidence": 0.87,
    "processing_time": 120.5,
    "files_per_second": 0.83,
    "errors": [...]
}
```

##### save_results()

処理結果をExcelファイルに保存します。

```python
def save_results(self, results: List[Optional[AnalysisResult]]) -> Path
```

**使用例:**

```python
results = processor.process_batch(agent)
statistics = processor.generate_statistics(results)
excel_path = processor.save_results(results)

print(f"統計: {statistics}")
print(f"結果保存先: {excel_path}")
```

## Streamlit WebUI API

### StreamlitApp クラス

WebUIの主要機能を提供するクラス。

#### 初期化

```python
from src.ui.app_logic import StreamlitApp

config = {
    "upload_dir": "data/uploads",     # アップロードディレクトリ
    "output_dir": "data/output",      # 出力ディレクトリ
    "max_file_size_mb": 10,           # 最大ファイルサイズ（MB）
    "allowed_extensions": [".png", ".jpg", ".jpeg"],  # 許可拡張子
    "auto_save": True                 # 自動保存
}

app = StreamlitApp(config)
```

#### メソッド一覧

##### validate_uploaded_file()

アップロードファイルの検証を行います。

```python
def validate_uploaded_file(self, uploaded_file) -> Tuple[bool, str]
```

**戻り値:**
- `Tuple[bool, str]`: (有効かどうか, メッセージ)

##### analyze_drawing()

図面解析を実行します。

```python
def analyze_drawing(self, uploaded_file, agent) -> AnalysisResult
```

##### update_analysis_result()

解析結果を更新します。

```python
def update_analysis_result(
    self, 
    result: AnalysisResult, 
    field_name: str, 
    new_value: str
) -> AnalysisResult
```

##### export_to_excel()

解析結果をExcelに出力します。

```python
def export_to_excel(self, result: AnalysisResult) -> Path
```

##### run_batch_processing()

バッチ処理を実行します。

```python
def run_batch_processing(self, input_dir: str, agent) -> Optional[Path]
```

**使用例:**

```python
# ファイル検証
is_valid, message = app.validate_uploaded_file(uploaded_file)

if is_valid:
    # 解析実行
    result = app.analyze_drawing(uploaded_file, agent)
    
    # 結果修正
    updated_result = app.update_analysis_result(result, "部品番号", "A-456")
    
    # Excel出力
    excel_path = app.export_to_excel(updated_result)
```

## 共通データモデル

### AnalysisResult

解析結果を表すメインデータモデル。

```python
@dataclass
class AnalysisResult:
    drawing_path: str
    extracted_data: Dict[str, ExtractionResult]
    template_id: Optional[str] = None
    product_type: Optional[str] = None
    quality_metrics: QualityMetrics = field(default_factory=QualityMetrics)
    processing_metrics: ProcessingMetrics = field(default_factory=ProcessingMetrics)
    a4_info: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    result_id: Optional[str] = None
```

### ExtractionResult

個別フィールドの抽出結果。

```python
@dataclass
class ExtractionResult:
    field_name: str
    value: Any
    confidence: float
    position: Optional[Dict[str, int]] = None
    extraction_method: ExtractionMethod = ExtractionMethod.AI_VISION
    field_type: FieldType = FieldType.TEXT
    raw_value: Optional[str] = None
    validation_status: str = "unknown"
    notes: Optional[str] = None
```

### QualityMetrics

品質メトリクス情報。

```python
@dataclass
class QualityMetrics:
    overall_confidence: float = 0.0
    high_confidence_fields: int = 0
    total_fields: int = 0
    extraction_completeness: float = 0.0
    validation_pass_rate: float = 0.0
```

### ProcessingMetrics

処理メトリクス情報。

```python
@dataclass
class ProcessingMetrics:
    processing_time: float = 0.0
    api_calls: int = 0
    tokens_used: int = 0
    image_preprocessing_time: float = 0.0
    ai_analysis_time: float = 0.0
    post_processing_time: float = 0.0
```

## エラーハンドリング

### 例外クラス

#### BatchProcessingError

バッチ処理固有の例外。

```python
class BatchProcessingError(Exception):
    """バッチ処理固有の例外"""
    pass
```

**使用例:**

```python
try:
    results = processor.process_batch(agent)
    excel_path = processor.save_results(results)
except BatchProcessingError as e:
    print(f"バッチ処理エラー: {e}")
```

#### DrawingAnalysisError

図面解析（画像の読み込み・OpenAI API呼び出し・応答の解釈）に失敗した場合の例外。

```python
from src.core.agent import DrawingAnalysisError
```

バッチ処理では、ファイル単位の解析エラーは例外として伝播せず、リトライ後に `run()` の戻り値の `errors` / `file_results` に記録されます。

## 設定例

### 本格運用向け設定

```python
# Excel管理設定
excel_config = {
    "output_dir": "/data/excel_output",
    "template_dir": "/data/templates",
    "default_template": "production_template.xlsx"
}

# バッチ処理設定
batch_config = {
    "input_dir": "/data/batch_input",
    "output_dir": "/data/batch_output",
    "max_workers": 8,               # CPU数に応じて調整
    "batch_size": 20,
    "supported_formats": [".png", ".jpg", ".jpeg", ".pdf"],
    "retry_count": 3
}

# WebUI設定
ui_config = {
    "upload_dir": "/tmp/uploads",
    "output_dir": "/data/ui_output",
    "max_file_size_mb": 50,
    "allowed_extensions": [".png", ".jpg", ".jpeg", ".pdf"],
    "auto_save": True
}
```

## バージョン情報

- **API Version**: 1.2.0
- **最終更新**: 2026年12月22日
