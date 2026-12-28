"""A4ImageProcessorのユニットテスト"""

import io

import cv2
import numpy as np
import pytest
from PIL import Image

from src.utils.image_processor import A4ImageProcessor


class TestA4ImageProcessor:
    """A4ImageProcessorのテストクラス"""

    @pytest.fixture
    def processor(self):
        """テスト用のプロセッサインスタンス"""
        return A4ImageProcessor()

    @pytest.fixture
    def mock_a4_image(self):
        """A4サイズのモック画像（300DPI）"""
        # A4サイズ: 210x297mm at 300DPI = 2480x3508 pixels
        return np.zeros((3508, 2480, 3), dtype=np.uint8)

    def test_初期化(self, processor):
        """プロセッサの初期化をテスト"""
        assert processor.A4_WIDTH_MM == 210
        assert processor.A4_HEIGHT_MM == 297
        assert processor.STANDARD_DPI == 300
        assert processor.SIZE_TOLERANCE_MM == 2

    def test_a4サイズ検出_正常なA4縦向き(self, processor):
        """正常なA4縦向き図面のサイズ検出をテスト"""
        # Given: A4縦向きのサイズ（300DPI）
        width = 2480  # 210mm at 300DPI
        height = 3508  # 297mm at 300DPI
        dpi = 300

        # When
        is_valid, scale_factor = processor._check_a4_size(width, height, dpi)

        # Then
        assert is_valid == True
        assert abs(scale_factor - 1.0) < 0.01  # スケール係数は1.0に近い

    def test_a4サイズ検出_正常なA4横向き(self, processor):
        """正常なA4横向き図面のサイズ検出をテスト"""
        # Given: A4横向きのサイズ（300DPI）
        width = 3508  # 297mm at 300DPI
        height = 2480  # 210mm at 300DPI
        dpi = 300

        # When
        is_valid, scale_factor = processor._check_a4_size(width, height, dpi)

        # Then
        assert is_valid == True
        assert abs(scale_factor - 1.0) < 0.01

    def test_a4サイズ検出_許容誤差内(self, processor):
        """許容誤差内のA4サイズ検出をテスト"""
        # Given: 許容誤差（±2mm）の半分だけ小さいA4サイズ
        dpi = processor.STANDARD_DPI
        margin_mm = processor.SIZE_TOLERANCE_MM / 2
        width = self._mm_to_px(processor.A4_WIDTH_MM - margin_mm, dpi)
        height = self._mm_to_px(processor.A4_HEIGHT_MM - margin_mm, dpi)

        # When
        is_valid, scale_factor = processor._check_a4_size(width, height, dpi)

        # Then
        assert is_valid == True

    def test_a4サイズ検出_許容誤差外(self, processor):
        """許容誤差外のサイズ検出をテスト"""
        # Given: A3サイズ（297x420mm）
        width = 3508  # 297mm at 300DPI
        height = 4961  # 420mm at 300DPI
        dpi = 300

        # When
        is_valid, scale_factor = processor._check_a4_size(width, height, dpi)

        # Then
        assert is_valid == False

    def test_dpi検出_正常値(self, processor, tmp_path):
        """メタデータにDPIがある画像のDPI検出をテスト"""
        # Given: 200DPIのメタデータを持つ画像
        expected_dpi = 200
        image_path = tmp_path / "with_dpi.png"
        Image.new("RGB", (100, 100), "white").save(image_path, dpi=(expected_dpi, expected_dpi))

        # When
        dpi = processor._get_image_dpi(str(image_path))

        # Then
        assert dpi == expected_dpi

    def test_dpi検出_メタデータなし(self, processor, tmp_path):
        """メタデータがない場合は標準DPIを使うことをテスト"""
        # Given: DPI情報のない画像
        image_path = tmp_path / "without_dpi.png"
        Image.new("RGB", (100, 100), "white").save(image_path)

        # When
        dpi = processor._get_image_dpi(str(image_path))

        # Then
        assert dpi == processor.STANDARD_DPI

    def test_画像読み込みエラー(self, processor, tmp_path):
        """画像として読み込めないファイルのエラーをテスト"""
        # Given: 画像ではないファイル
        broken_path = tmp_path / "broken.png"
        broken_path.write_text("画像ではありません", encoding="utf-8")

        # When/Then
        with pytest.raises(ValueError, match="画像の読み込みに失敗しました"):
            processor.analyze_a4_drawing(str(broken_path))

    def test_画質評価_高品質(self, processor):
        """コントラストとエッジがはっきりした画像は高いスコアになることをテスト"""
        # Given: 白黒の細かい市松模様（高コントラスト・高シャープネス）
        cell_px = 4
        tiles = np.indices((100, 100)).sum(axis=0) // cell_px % 2
        sharp_image = cv2.cvtColor((tiles * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        flat_image = np.full((100, 100, 3), 128, dtype=np.uint8)

        # When
        sharp_score = processor._calculate_quality_score(sharp_image)
        flat_score = processor._calculate_quality_score(flat_image)

        # Then
        assert 0.0 <= flat_score <= 1.0
        assert 0.0 <= sharp_score <= 1.0
        assert sharp_score > flat_score

    def test_a4図面解析_横向き(self, processor, tmp_path):
        """横向きA4画像がA4として判定されることをテスト"""
        # Given: 横向きA4（標準DPI）の画像
        dpi = processor.STANDARD_DPI
        size = (
            self._mm_to_px(processor.A4_HEIGHT_MM, dpi),
            self._mm_to_px(processor.A4_WIDTH_MM, dpi)
        )
        image_path = tmp_path / "landscape.png"
        Image.new("RGB", size, "white").save(image_path, dpi=(dpi, dpi))

        # When
        info = processor.analyze_a4_drawing(str(image_path))

        # Then
        assert info.is_valid_a4 == True
        assert info.orientation == "landscape"

    @pytest.mark.parametrize("scan_dpi, metadata_dpi", [
        (200, None),   # DPI情報のないスキャン画像
        (96, 96),      # 画面解像度で書き出した画像（ソフトウェアの既定値のDPI）
        (400, 72),     # 高解像度だがDPI情報が既定値のままの画像
    ])
    def test_a4図面解析_DPI情報が頼れない画像は縦横比で判定(self, processor, tmp_path, scan_dpi, metadata_dpi):
        """信頼できるDPI情報がなくても、A4の縦横比の画像はA4として判定されることをテスト"""
        # Given: A4を scan_dpi で画像化したサイズの画像
        size = (
            self._mm_to_px(processor.A4_WIDTH_MM, scan_dpi),
            self._mm_to_px(processor.A4_HEIGHT_MM, scan_dpi)
        )
        image_path = tmp_path / "scan.png"
        save_options = {"dpi": (metadata_dpi, metadata_dpi)} if metadata_dpi else {}
        Image.new("RGB", size, "white").save(image_path, **save_options)

        # When
        info = processor.analyze_a4_drawing(str(image_path))

        # Then: A4として判定され、解像度はA4と仮定した推定値になる
        assert info.is_valid_a4 is True
        assert info.dpi == pytest.approx(scan_dpi, abs=1)

    def test_a4図面解析_縦横比が異なる画像はA4ではない(self, processor, tmp_path):
        """DPI情報がなく、縦横比もA4と異なる画像はA4と判定されないことをテスト"""
        # Given: 正方形の画像
        image_path = tmp_path / "square.png"
        Image.new("RGB", (2000, 2000), "white").save(image_path)

        # When
        info = processor.analyze_a4_drawing(str(image_path))

        # Then
        assert info.is_valid_a4 is False

    def test_a4図面解析_実寸が分かる場合はA3をA4と判定しない(self, processor, tmp_path):
        """DPIが記録されていて実寸が分かる場合、縦横比が同じA3はA4と判定されないことをテスト"""
        # Given: 標準DPIのA3サイズ（A4の長辺 × A4の短辺の2倍）の画像
        dpi = processor.STANDARD_DPI
        size = (
            self._mm_to_px(processor.A4_HEIGHT_MM, dpi),
            self._mm_to_px(processor.A4_WIDTH_MM * 2, dpi)
        )
        image_path = tmp_path / "a3.png"
        Image.new("RGB", size, "white").save(image_path, dpi=(dpi, dpi))

        # When
        info = processor.analyze_a4_drawing(str(image_path))

        # Then
        assert info.is_valid_a4 is False

    def test_a4図面解析_PDFは実寸で判定(self, processor, tmp_path):
        """PDFは実寸が分かるため、A4はA4、A3はA4ではないと判定されることをテスト"""
        # Given: A4とA3のPDF
        dpi = processor.STANDARD_DPI
        a4_size = (
            self._mm_to_px(processor.A4_WIDTH_MM, dpi),
            self._mm_to_px(processor.A4_HEIGHT_MM, dpi)
        )
        a3_size = (a4_size[1], a4_size[0] * 2)
        a4_path, a3_path = tmp_path / "a4.pdf", tmp_path / "a3.pdf"
        Image.new("RGB", a4_size, "white").save(a4_path, resolution=dpi)
        Image.new("RGB", a3_size, "white").save(a3_path, resolution=dpi)

        # When/Then
        assert processor.analyze_a4_drawing(str(a4_path)).is_valid_a4 is True
        assert processor.analyze_a4_drawing(str(a3_path)).is_valid_a4 is False

    def test_送信用画像_上限以下はそのままPNG(self, processor, tmp_path):
        """長辺が上限以下の画像は縮小せずPNGで返すことをテスト"""
        # Given
        size = (200, 300)
        image_path = tmp_path / "small.jpg"
        Image.new("RGB", size, "white").save(image_path)

        # When
        data, mime_type = processor.prepare_image_for_upload(str(image_path), max_edge_px=max(size))

        # Then
        assert mime_type == "image/png"
        assert Image.open(io.BytesIO(data)).size == size

    def test_送信用画像_上限超過は縮小(self, processor, tmp_path):
        """長辺が上限を超える画像は縦横比を保って縮小することをテスト"""
        # Given
        max_edge_px = 500
        image_path = tmp_path / "large.png"
        Image.new("RGB", (1000, 2000), "white").save(image_path)

        # When
        data, _ = processor.prepare_image_for_upload(str(image_path), max_edge_px=max_edge_px)

        # Then
        assert Image.open(io.BytesIO(data)).size == (max_edge_px // 2, max_edge_px)

    def test_送信用画像_TIFFはPNGに変換(self, processor, tmp_path):
        """APIが直接受け付けないTIFFをPNGに変換することをテスト"""
        # Given
        image_path = tmp_path / "drawing.tif"
        Image.new("RGB", (100, 100), "white").save(image_path)

        # When
        data, mime_type = processor.prepare_image_for_upload(str(image_path))

        # Then
        assert mime_type == "image/png"
        assert Image.open(io.BytesIO(data)).format == "PNG"

    def test_送信用画像_読み込めないファイル(self, processor, tmp_path):
        """画像として読み込めないファイルはエラーになることをテスト"""
        # Given
        broken_path = tmp_path / "broken.png"
        broken_path.write_text("画像ではありません", encoding="utf-8")

        # When/Then
        with pytest.raises(ValueError, match="画像の読み込みに失敗しました"):
            processor.prepare_image_for_upload(str(broken_path))

    @staticmethod
    def _mm_to_px(length_mm: float, dpi: int) -> int:
        """mmをピクセル数に変換"""
        return round(length_mm * dpi / 25.4)
