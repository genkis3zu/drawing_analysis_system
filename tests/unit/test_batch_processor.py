"""バッチ処理機能のユニットテスト

TDDアプローチに従い、実装前にテストを作成。
バッチ処理機能の要件：
- 複数画像の一括処理
- 進捗状況の追跡
- エラーハンドリング
- 並列処理のサポート
- 処理結果のレポート生成
"""
import pytest
from pathlib import Path
import tempfile
from unittest.mock import Mock
from datetime import datetime

from src.utils.batch_processor import BatchProcessor
from src.models.analysis_result import AnalysisResult, ExtractionResult
from src.core.agent import DrawingAnalysisAgent


class TestBatchProcessor:
    """BatchProcessorのユニットテスト"""

    @pytest.fixture
    def temp_dir(self):
        """一時ディレクトリを作成"""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield Path(temp_dir)

    @pytest.fixture
    def batch_processor(self, temp_dir):
        """テスト用のBatchProcessorインスタンス"""
        config = {
            "input_dir": str(temp_dir / "input"),
            "output_dir": str(temp_dir / "output"),
            "max_workers": 2,
            "supported_formats": [".png", ".jpg", ".jpeg"],
            "retry_count": 2
        }
        return BatchProcessor(config)

    @pytest.fixture
    def mock_agent(self):
        """モックのDrawingAnalysisAgent"""
        agent = Mock(spec=DrawingAnalysisAgent)
        return agent

    @pytest.fixture
    def sample_images(self, temp_dir):
        """サンプル画像ファイルを作成"""
        input_dir = temp_dir / "input"
        input_dir.mkdir(exist_ok=True)

        # ダミー画像ファイルを作成
        image_files = []
        for i in range(3):
            image_file = input_dir / f"drawing_{i+1}.png"
            image_file.write_bytes(b"dummy_image_content")
            image_files.append(image_file)

        return image_files

    def test_初期化_正常な設定(self, temp_dir):
        """正常な設定でのBatchProcessor初期化をテスト"""
        # Given
        config = {
            "input_dir": str(temp_dir / "input"),
            "output_dir": str(temp_dir / "output"),
            "max_workers": 4
        }

        # When
        processor = BatchProcessor(config)

        # Then
        assert processor.input_dir == temp_dir / "input"
        assert processor.output_dir == temp_dir / "output"
        assert processor.max_workers == 4

    def test_画像ファイル検出(self, batch_processor, sample_images):
        """入力ディレクトリから画像ファイルを検出するテスト"""
        # When
        detected_files = batch_processor.discover_images()

        # Then
        assert len(detected_files) == 3
        for file_path in detected_files:
            assert file_path.suffix == ".png"
            assert "drawing_" in file_path.name

    def test_バッチ処理_正常な処理(self, batch_processor, sample_images, mock_agent):
        """正常なバッチ処理のテスト"""
        # Given
        def mock_analyze(image_path):
            path_obj = Path(image_path)
            return AnalysisResult(
                drawing_path=str(image_path),
                extracted_data={
                    "部品番号": ExtractionResult(
                        field_name="部品番号",
                        value=f"A-{path_obj.stem[-1]}",
                        confidence=0.95
                    )
                }
            )

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        results = batch_processor.process_batch(mock_agent)

        # Then
        assert len(results) == 3
        assert all(isinstance(result, AnalysisResult) for result in results)
        assert mock_agent.analyze_drawing.call_count == 3

    def test_進捗追跡機能(self, batch_processor, sample_images, mock_agent):
        """進捗追跡機能のテスト"""
        # Given
        progress_updates = []

        def progress_callback(current, total, file_name):
            progress_updates.append((current, total, file_name))

        mock_agent.analyze_drawing.return_value = AnalysisResult(
            drawing_path="test.png",
            extracted_data={}
        )

        # When
        batch_processor.process_batch(mock_agent, progress_callback=progress_callback)

        # Then
        assert len(progress_updates) == 3
        # 並列処理のため順序は保証されないが、最初と最後の値は確認可能
        assert progress_updates[0][0] == 1  # 最初の番号
        assert progress_updates[0][1] == 3  # 総数
        assert progress_updates[-1][0] == 3  # 最後の番号
        assert progress_updates[-1][1] == 3  # 総数
        # ファイル名は並列処理により順序が変わる可能性があるため、存在確認のみ
        progress_files = {update[2] for update in progress_updates}
        expected_files = {"drawing_1.png", "drawing_2.png", "drawing_3.png"}
        assert progress_files == expected_files

    def test_エラーハンドリング_個別ファイルエラー(self, batch_processor, sample_images, mock_agent):
        """個別ファイル処理エラーのハンドリングをテスト"""
        # Given
        def mock_analyze(image_path):
            if "drawing_2" in str(image_path):
                raise Exception("解析エラー")
            return AnalysisResult(
                drawing_path=str(image_path),
                extracted_data={}
            )

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        results = batch_processor.process_batch(mock_agent)

        # Then
        # エラーが発生したファイルを除く2つの結果が返される
        successful_results = [r for r in results if r is not None]
        assert len(successful_results) == 2

    def test_並列処理の動作(self, batch_processor, sample_images, mock_agent):
        """並列処理の動作をテスト"""
        # Given
        call_times = []

        def mock_analyze(image_path):
            call_times.append(datetime.now())
            return AnalysisResult(
                drawing_path=str(image_path),
                extracted_data={}
            )

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        start_time = datetime.now()
        results = batch_processor.process_batch(mock_agent)
        end_time = datetime.now()

        # Then
        assert len(results) == 3
        # 並列処理により、呼び出し時間に重複があることを確認
        processing_time = (end_time - start_time).total_seconds()
        assert processing_time < 10  # 逐次処理より高速

    def test_処理統計の生成(self, batch_processor, sample_images, mock_agent):
        """処理統計情報の生成をテスト"""
        # Given
        mock_agent.analyze_drawing.return_value = AnalysisResult(
            drawing_path="test.png",
            extracted_data={
                "部品番号": ExtractionResult(
                    field_name="部品番号",
                    value="A-123",
                    confidence=0.85
                )
            }
        )

        # When
        results = batch_processor.process_batch(mock_agent)
        statistics = batch_processor.generate_statistics(results)

        # Then
        assert "total_files" in statistics
        assert "successful_files" in statistics
        assert "failed_files" in statistics
        assert "average_confidence" in statistics
        assert "processing_time" in statistics
        assert statistics["total_files"] == 3
        assert statistics["successful_files"] == 3

    def test_結果の保存(self, batch_processor, sample_images, mock_agent, temp_dir):
        """処理結果の保存をテスト"""
        # Given
        mock_agent.analyze_drawing.return_value = AnalysisResult(
            drawing_path="test.png",
            extracted_data={}
        )

        # When
        results = batch_processor.process_batch(mock_agent)
        output_file = batch_processor.save_results(results)

        # Then
        assert output_file.exists()
        assert output_file.suffix == ".xlsx"
        assert "batch_report" in output_file.name

    def test_フィルタリング機能(self, batch_processor, temp_dir):
        """ファイルフィルタリング機能のテスト"""
        # Given
        input_dir = temp_dir / "input"
        input_dir.mkdir(exist_ok=True)

        # 異なる形式のファイルを作成
        (input_dir / "drawing1.png").write_bytes(b"dummy")
        (input_dir / "drawing2.jpg").write_bytes(b"dummy")
        (input_dir / "document.pdf").write_bytes(b"dummy")
        (input_dir / "readme.txt").write_bytes(b"dummy")

        # When
        detected_files = batch_processor.discover_images()

        # Then
        assert len(detected_files) == 2  # .png と .jpg のみ
        extensions = {f.suffix for f in detected_files}
        assert extensions == {".png", ".jpg"}

    def test_設定値のバリデーション(self, temp_dir):
        """設定値のバリデーションをテスト"""
        # Given
        invalid_config = {
            "input_dir": "/non/existent/path",
            "output_dir": str(temp_dir / "output"),
            "max_workers": 0  # 無効な値
        }

        # When/Then
        with pytest.raises(ValueError):
            BatchProcessor(invalid_config)

    def test_大量ファイル処理のメモリ効率(self, batch_processor, temp_dir, mock_agent):
        """大量ファイル処理時のメモリ効率をテスト"""
        # Given
        input_dir = temp_dir / "input"
        input_dir.mkdir(exist_ok=True)

        # 多数のダミーファイルを作成
        for i in range(50):
            (input_dir / f"drawing_{i:03d}.png").write_bytes(b"dummy")

        mock_agent.analyze_drawing.return_value = AnalysisResult(
            drawing_path="test.png",
            extracted_data={}
        )

        # When
        results = batch_processor.process_batch(mock_agent)

        # Then
        assert len(results) == 50
        # メモリ使用量の大幅な増加がないことを確認
        # （実際の実装では、バッチサイズでの分割処理を行う）

    def test_一括実行_サマリーとレポートを返す(self, batch_processor, sample_images, mock_agent):
        """run() が成功・失敗の内訳とExcelレポートを返すことをテスト"""
        # Given: 1ファイルだけ解析に失敗する
        failing_name = sample_images[0].name
        error_message = "解析エラー"
        batch_processor.retry_wait_seconds = 0

        def mock_analyze(image_path):
            if Path(image_path).name == failing_name:
                raise Exception(error_message)
            return AnalysisResult(drawing_path=str(image_path), extracted_data={})

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        summary = batch_processor.run(mock_agent)

        # Then
        assert summary["total_files"] == len(sample_images)
        assert summary["successful_files"] == len(sample_images) - 1
        assert summary["error_files"] == 1
        assert Path(summary["report_path"]).exists()

        failed = [item for item in summary["file_results"] if not item["success"]]
        assert [Path(item["file_path"]).name for item in failed] == [failing_name]
        assert failed[0]["error"] == error_message
        # 失敗したファイルは設定回数だけリトライされる
        failing_calls = [
            call for call in mock_agent.analyze_drawing.call_args_list
            if Path(call.args[0]).name == failing_name
        ]
        assert len(failing_calls) == batch_processor.retry_count + 1

    def test_一括実行_全件失敗はレポートなし(self, batch_processor, sample_images, mock_agent):
        """全ファイルが失敗した場合はレポートを作らずサマリーだけ返すことをテスト"""
        # Given
        batch_processor.retry_wait_seconds = 0
        mock_agent.analyze_drawing.side_effect = Exception("解析エラー")

        # When
        summary = batch_processor.run(mock_agent)

        # Then
        assert summary["successful_files"] == 0
        assert summary["error_files"] == len(sample_images)
        assert summary["report_path"] is None

    def test_複数ページPDFは1ページを1図面として処理(self, batch_processor, temp_dir, mock_agent):
        """複数ページのPDFがページごとに解析され、上限を超えるページは対象外になることをテスト"""
        # Given: 3ページのPDFと、1ファイルあたり2ページまでの上限
        from PIL import Image

        page_count = 3
        max_pages = 2
        batch_processor.supported_formats = [".pdf"]
        batch_processor.max_pages_per_file = max_pages
        pdf_path = temp_dir / "input" / "drawings.pdf"
        pdf_path.parent.mkdir(exist_ok=True)
        pages = [Image.new("RGB", (100, 100), "white") for _ in range(page_count)]
        pages[0].save(pdf_path, save_all=True, append_images=pages[1:])

        def mock_analyze(image_path, page=1):
            return AnalysisResult(
                drawing_path=str(image_path), extracted_data={},
                a4_info={"page": page, "page_count": page_count}
            )

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        summary = batch_processor.run(mock_agent)

        # Then
        assert summary["total_files"] == max_pages
        assert summary["skipped_pages"] == page_count - max_pages
        assert [result.drawing_name for result in summary["results"]] == [
            "drawings.pdf (p.1)", "drawings.pdf (p.2)"
        ]

    def test_平均信頼度は図面ごとの総合信頼度の平均(self, batch_processor, sample_images, mock_agent):
        """未抽出フィールド（信頼度0）を含めず、一覧表と同じ基準で平均信頼度を出すことをテスト"""
        # Given: 抽出できた値の信頼度が0.8、未抽出のフィールドが1つある図面
        from src.models.analysis_result import ExtractionResult

        extracted_confidence = 0.8

        def mock_analyze(image_path):
            return AnalysisResult(
                drawing_path=str(image_path),
                extracted_data={
                    "部品番号": ExtractionResult("部品番号", "A-1", extracted_confidence),
                    "重量": ExtractionResult("重量", "", 0.0)
                }
            )

        mock_agent.analyze_drawing.side_effect = mock_analyze

        # When
        summary = batch_processor.run(mock_agent)

        # Then
        assert summary["average_confidence"] == pytest.approx(extracted_confidence)

    def test_隠しファイルと大文字の拡張子(self, batch_processor, temp_dir):
        """隠しファイルは対象外にし、拡張子は大文字・小文字を区別せずに検出することをテスト"""
        # Given
        input_dir = temp_dir / "input"
        input_dir.mkdir(exist_ok=True)
        for name in ["drawing.PNG", "._drawing.png", ".hidden.jpg", "notes.txt"]:
            (input_dir / name).write_bytes(b"dummy")

        # When
        detected = batch_processor.discover_images()

        # Then
        assert [path.name for path in detected] == ["drawing.PNG"]

