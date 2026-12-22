# src/utils/batch_processor.py

import time
import logging
from pathlib import Path
from typing import Dict, List, Any, Optional, Callable, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from ..core.agent import DrawingAnalysisAgent
from ..models.analysis_result import AnalysisResult
from .config import SystemConfig
from .excel_manager import DEFAULT_CONFIDENCE_THRESHOLD, ExcelManager
from .image_processor import A4ImageProcessor, PDF_SUFFIX, TIFF_SUFFIXES

# 複数ページを持ちうる形式（それ以外はファイルを開かずに1ページとして扱う）
MULTI_PAGE_SUFFIXES = {PDF_SUFFIX, *TIFF_SUFFIXES}

# 1ファイルあたりの最大解析ページ数のデフォルト値
DEFAULT_MAX_PAGES_PER_FILE = 50

# 解析対象の1図面（ファイル、ページ番号、ファイルの総ページ数）
DrawingTask = Tuple[Path, int, int]


class BatchProcessingError(Exception):
    """バッチ処理固有の例外"""
    pass


class BatchProcessor:
    """バッチ処理管理クラス"""
    
    def __init__(self, config: Dict[str, Any]):
        """初期化
        
        Args:
            config: 設定辞書。以下のキーを含む：
                - input_dir: 入力ディレクトリ（必須）
                - output_dir: 出力ディレクトリ（必須）
                - max_workers: 最大並列実行数（デフォルト: 4）
                - batch_size: バッチサイズ（デフォルト: 10）
                - supported_formats: サポート形式（デフォルト: ['.png', '.jpg', '.jpeg']）
                - retry_count: リトライ回数（デフォルト: 2）
                - retry_wait_seconds: リトライ前の待機秒数（デフォルト: 1.0）
                - max_pages_per_file: 複数ページのPDF・TIFFで解析する最大ページ数（デフォルト: 50）
                - field_names: Excel一覧シートの先頭に並べるフィールド名（オプション）
                - confidence_threshold: 要確認として色付けする信頼度の閾値（デフォルト: 0.7）
        
        Raises:
            ValueError: 無効な設定値の場合
        """
        self._validate_config(config)
        
        self.input_dir = Path(config["input_dir"])
        self.output_dir = Path(config["output_dir"])
        self.max_workers = config.get("max_workers", 4)
        self.batch_size = config.get("batch_size", 10)
        self.supported_formats = config.get("supported_formats", [".png", ".jpg", ".jpeg"])
        self.retry_count = config.get("retry_count", 2)
        self.retry_wait_seconds = config.get("retry_wait_seconds", 1.0)
        self.max_pages_per_file = config.get("max_pages_per_file", DEFAULT_MAX_PAGES_PER_FILE)
        self.field_names = config.get("field_names")
        self.confidence_threshold = config.get("confidence_threshold", DEFAULT_CONFIDENCE_THRESHOLD)
        self.image_processor = A4ImageProcessor()
        
        # ディレクトリ作成
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # ログ設定
        self.logger = logging.getLogger(__name__)
        
        # 処理統計
        self.processing_stats = {
            "start_time": None,
            "end_time": None,
            "total_files": 0,
            "successful_files": 0,
            "failed_files": 0,
            "skipped_pages": 0,
            "errors": []
        }
    
    def _validate_config(self, config: Dict[str, Any]) -> None:
        """設定値をバリデーション
        
        Args:
            config: 設定辞書
            
        Raises:
            ValueError: 無効な設定値の場合
        """
        required_keys = ["input_dir", "output_dir"]
        for key in required_keys:
            if key not in config:
                raise ValueError(f"必須設定項目が不足しています: {key}")
        
        # 値の確認を先に行う（不正な設定ではディレクトリを作成しない）
        max_workers = config.get("max_workers", 4)
        if max_workers <= 0:
            raise ValueError(f"max_workersは1以上である必要があります: {max_workers}")
        
        # input_dirがなければ作成
        input_path = Path(config["input_dir"])
        if not input_path.exists():
            input_path.mkdir(parents=True, exist_ok=True)
    
    def discover_images(self) -> List[Path]:
        """入力ディレクトリから画像ファイルを検出
        
        Returns:
            List[Path]: 検出された画像ファイルのリスト
        """
        image_files = []
        
        for file_path in self.input_dir.iterdir():
            if file_path.is_file() and file_path.suffix.lower() in self.supported_formats:
                image_files.append(file_path)
        
        # ファイル名でソート
        image_files.sort(key=lambda x: x.name)
        
        self.logger.info(f"{len(image_files)}個の画像ファイルを検出しました")
        return image_files
    
    def discover_drawings(self) -> List[DrawingTask]:
        """解析対象の図面（ファイルのページ単位）を列挙する
        
        複数ページのPDF・TIFFは1ページを1図面として扱う。max_pages_per_file を
        超えるページは対象外とし、件数を processing_stats["skipped_pages"] に記録する。
        
        Returns:
            List[DrawingTask]: (ファイルパス, ページ番号, 総ページ数) のリスト
        """
        tasks: List[DrawingTask] = []
        skipped_pages = 0
        
        for file_path in self.discover_images():
            page_count = 1
            if file_path.suffix.lower() in MULTI_PAGE_SUFFIXES:
                try:
                    page_count = self.image_processor.get_page_count(str(file_path))
                except ValueError as e:
                    # 読み込めないファイルは解析時にエラーとして集計する
                    self.logger.warning(f"ページ数を取得できません: {file_path.name}: {e}")
            
            target_pages = min(page_count, self.max_pages_per_file)
            if page_count > target_pages:
                skipped_pages += page_count - target_pages
                self.logger.warning(
                    f"{file_path.name}: {page_count}ページ中、先頭{target_pages}ページのみ解析します"
                )
            
            tasks.extend((file_path, page, page_count) for page in range(1, target_pages + 1))
        
        self.processing_stats["skipped_pages"] = skipped_pages
        return tasks
    
    @staticmethod
    def task_label(task: DrawingTask) -> str:
        """図面の表示名（複数ページのファイルはページ番号付き）"""
        file_path, page, page_count = task
        return f"{file_path.name} (p.{page})" if page_count > 1 else file_path.name
    
    def process_batch(
        self,
        agent: DrawingAnalysisAgent,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        resume_from_existing: bool = False
    ) -> List[Optional[AnalysisResult]]:
        """バッチ処理を実行
        
        Args:
            agent: 図面解析エージェント
            progress_callback: 進捗コールバック関数 (current, total, 図面名)
            resume_from_existing: 既存結果から再開するか
            
        Returns:
            List[Optional[AnalysisResult]]: 解析結果のリスト（失敗時はNone）
        """
        # 統計初期化（同じインスタンスで再実行しても前回の結果が混ざらないようにする）
        self.processing_stats = {
            "start_time": datetime.now(),
            "end_time": None,
            "total_files": 0,
            "successful_files": 0,
            "failed_files": 0,
            "skipped_pages": 0,
            "errors": []
        }
        
        tasks = self.discover_drawings()
        
        if not tasks:
            self.logger.warning("処理対象の画像ファイルが見つかりません")
            return []
        
        self.processing_stats["total_files"] = len(tasks)
        
        results = []
        
        # 並列処理実行
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            # 各図面を並列処理用にサブミット
            future_to_task = {
                executor.submit(self._process_single_file, agent, task[0], task[1], task[2]): task
                for task in tasks
            }
            
            # 完了したタスクから結果を収集
            for i, future in enumerate(as_completed(future_to_task), 1):
                task = future_to_task[future]
                label = self.task_label(task)
                
                try:
                    result = future.result()
                    results.append(result)
                    
                    if result is not None:
                        self.processing_stats["successful_files"] += 1
                    else:
                        self.processing_stats["failed_files"] += 1
                    
                except Exception as e:
                    self.logger.error(f"ファイル処理エラー {label}: {e}")
                    results.append(None)
                    self.processing_stats["failed_files"] += 1
                    self.processing_stats["errors"].append({
                        "file": str(task[0].parent / label),
                        "error": str(e),
                        "timestamp": datetime.now().isoformat()
                    })
                
                # 進捗コールバック呼び出し
                if progress_callback:
                    progress_callback(i, len(tasks), label)
        
        self.processing_stats["end_time"] = datetime.now()
        
        self.logger.info(
            f"バッチ処理完了: {self.processing_stats['successful_files']}/{self.processing_stats['total_files']} 成功"
        )
        
        return results
    
    def _process_single_file(
        self,
        agent: DrawingAnalysisAgent,
        file_path: Path,
        page: int = 1,
        page_count: int = 1
    ) -> Optional[AnalysisResult]:
        """単一図面の処理
        
        Args:
            agent: 図面解析エージェント
            file_path: 処理対象ファイル
            page: 解析するページ番号
            page_count: ファイルの総ページ数
            
        Returns:
            Optional[AnalysisResult]: 解析結果
            
        Raises:
            Exception: 最大試行回数まで失敗した場合、最後のエラー
        """
        for attempt in range(self.retry_count + 1):
            try:
                self.logger.debug(f"処理開始: {file_path.name} p.{page} (試行 {attempt + 1})")
                
                if page_count > 1:
                    result = agent.analyze_drawing(str(file_path), page=page)
                else:
                    result = agent.analyze_drawing(str(file_path))
                
                self.logger.debug(f"処理完了: {file_path.name} p.{page}")
                return result
                
            except Exception as e:
                self.logger.warning(
                    f"ファイル処理失敗 {file_path.name} p.{page} "
                    f"(試行 {attempt + 1}/{self.retry_count + 1}): {e}"
                )
                
                if attempt == self.retry_count:
                    self.logger.error(f"最大試行回数に達しました: {file_path.name} p.{page}")
                    raise
                
                # リトライ前の待機
                time.sleep(self.retry_wait_seconds)
        
        return None
    
    def generate_statistics(self, results: List[Optional[AnalysisResult]]) -> Dict[str, Any]:
        """処理統計を生成
        
        Args:
            results: 処理結果のリスト
            
        Returns:
            Dict[str, Any]: 統計情報
        """
        successful_results = [r for r in results if r is not None]
        
        # 信頼度の統計
        confidences = []
        for result in successful_results:
            if result.extracted_data:
                confidences.extend([
                    field.confidence for field in result.extracted_data.values()
                ])
        
        avg_confidence = sum(confidences) / len(confidences) if confidences else 0.0
        
        # 処理時間
        processing_time = 0.0
        if self.processing_stats["start_time"] and self.processing_stats["end_time"]:
            processing_time = (
                self.processing_stats["end_time"] - self.processing_stats["start_time"]
            ).total_seconds()
        
        statistics = {
            "total_files": self.processing_stats["total_files"],
            "successful_files": self.processing_stats["successful_files"],
            "failed_files": self.processing_stats["failed_files"],
            "success_rate": (
                self.processing_stats["successful_files"] / self.processing_stats["total_files"]
                if self.processing_stats["total_files"] > 0 else 0.0
            ),
            "average_confidence": avg_confidence,
            "processing_time": processing_time,
            "files_per_second": (
                self.processing_stats["total_files"] / processing_time
                if processing_time > 0 else 0.0
            ),
            "skipped_pages": self.processing_stats["skipped_pages"],
            "errors": self.processing_stats["errors"]
        }
        
        return statistics
    
    def save_results(self, results: List[Optional[AnalysisResult]]) -> Path:
        """処理結果をExcelファイルに保存
        
        Args:
            results: 処理結果のリスト
            
        Returns:
            Path: 保存されたExcelファイルのパス
        """
        # 成功した結果のみを抽出
        successful_results = [r for r in results if r is not None]
        
        if not successful_results:
            raise BatchProcessingError("保存する有効な結果がありません")
        
        # 図面名の順に並べる（並列処理の完了順は不定のため）
        successful_results.sort(key=lambda result: (result.drawing_path, result.page))
        
        # Excel管理クラスを使用して保存
        excel_manager = ExcelManager({
            "output_dir": str(self.output_dir),
            "template_dir": str(self.output_dir)
        })
        
        # バッチレポートファイル名生成
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"batch_report_{timestamp}.xlsx"
        
        # Excel出力実行
        result_path = excel_manager.export_batch_results(
            successful_results,
            output_file,
            field_names=self.field_names,
            confidence_threshold=self.confidence_threshold
        )
        
        self.logger.info(f"バッチ処理結果を保存しました: {result_path}")
        return result_path
    
    def run(
        self,
        agent: DrawingAnalysisAgent,
        progress_callback: Optional[Callable[[int, int, str], None]] = None
    ) -> Dict[str, Any]:
        """バッチ処理を実行し、Excelレポートの保存まで行う
        
        Args:
            agent: 図面解析エージェント
            progress_callback: 進捗コールバック関数 (current, total, filename)
            
        Returns:
            Dict[str, Any]: 処理サマリー。以下のキーを含む：
                - total_files / successful_files / error_files: 図面数（複数ページは1ページ = 1図面）
                - skipped_pages: max_pages_per_file を超えたため解析しなかったページ数
                - success_rate: 成功率（0.0-1.0）
                - average_confidence: 平均信頼度（0.0-1.0）
                - total_time: 処理時間（秒）
                - file_results: ファイルごとの結果（file_path, success, confidence, field_count, error）
                - errors: エラー一覧（file, error, timestamp）
                - report_path: Excelレポートのパス（成功が0件の場合は None）
                - results: 成功した解析結果（AnalysisResult）を図面名順に並べたリスト
        """
        results = self.process_batch(agent, progress_callback=progress_callback)
        statistics = self.generate_statistics(results)
        
        report_path: Optional[Path] = None
        if any(result is not None for result in results):
            report_path = self.save_results(results)
        
        file_results = [
            {
                "file_path": str(Path(result.drawing_path).parent / result.drawing_name),
                "success": True,
                "confidence": result.confidence_score,
                "field_count": len(result.extracted_data),
                "error": None
            }
            for result in results if result is not None
        ]
        file_results.extend(
            {
                "file_path": error["file"],
                "success": False,
                "confidence": 0.0,
                "field_count": 0,
                "error": error["error"]
            }
            for error in statistics["errors"]
        )
        file_results.sort(key=lambda item: item["file_path"])
        
        return {
            "total_files": statistics["total_files"],
            "successful_files": statistics["successful_files"],
            "error_files": statistics["failed_files"],
            "success_rate": statistics["success_rate"],
            "average_confidence": statistics["average_confidence"],
            "total_time": statistics["processing_time"],
            "skipped_pages": statistics["skipped_pages"],
            "file_results": file_results,
            "errors": statistics["errors"],
            "report_path": str(report_path) if report_path else None,
            "results": sorted(
                (result for result in results if result is not None),
                key=lambda result: (result.drawing_path, result.page)
            )
        }


def create_batch_processor(
    config: SystemConfig,
    input_dir: str,
    output_dir: str,
    max_workers: Optional[int] = None,
    retry_count: Optional[int] = None
) -> BatchProcessor:
    """システム設定からバッチプロセッサを作成する
    
    Args:
        config: システム設定
        input_dir: 入力ディレクトリ
        output_dir: 出力ディレクトリ
        max_workers: 並列処理数。None の場合は設定値
        retry_count: リトライ回数。None の場合は設定値
        
    Returns:
        BatchProcessor: 設定を反映したバッチプロセッサ
    """
    processing_config = config.get_processing_config()
    return BatchProcessor({
        "input_dir": input_dir,
        "output_dir": output_dir,
        "max_workers": max_workers if max_workers is not None else processing_config["max_workers"],
        "batch_size": processing_config["batch_size"],
        "supported_formats": config.get_supported_formats(),
        "retry_count": retry_count if retry_count is not None else processing_config["retry_attempts"],
        "max_pages_per_file": config.get_max_pages_per_file(),
        "field_names": config.get_extraction_fields(),
        "confidence_threshold": config.get("extraction.confidence_threshold")
    })
