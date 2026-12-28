# src/utils/image_processor.py

import cv2
import numpy as np
from pathlib import Path
from typing import Any, Tuple, Optional, Union, cast, TypeGuard
import logging
from dataclasses import dataclass
from PIL import Image
from numpy.typing import NDArray

# PDFサポートの確認
try:
    import pdf2image
    PDF_SUPPORT = True
except ImportError:
    pdf2image = None
    PDF_SUPPORT = False
    logging.warning("pdf2image is not installed. PDF support will be disabled.")

# 複数ページを持ちうる形式
PDF_SUFFIX = '.pdf'
TIFF_SUFFIXES = {'.tif', '.tiff'}

# OpenCV画像型（BGRまたはグレースケール）
NDImageType = NDArray[np.uint8]
CVImage = NDArray[Union[np.uint8, np.float32, np.float64]]
ImageType = NDArray[np.uint8]


def ensure_uint8(image: NDArray[Any]) -> NDImageType:
    """画像をuint8型に変換"""
    if image.dtype != np.uint8:
        if image.dtype == np.float32 or image.dtype == np.float64:
            return np.clip(image * 255, 0, 255).astype(np.uint8)
        else:
            return np.clip(image, 0, 255).astype(np.uint8)
    return image


def is_valid_image(image: Optional[NDArray[Any]]) -> TypeGuard[CVImage]:
    """画像の有効性を確認"""
    return (
        image is not None and
        isinstance(image, np.ndarray) and
        image.size > 0 and
        len(image.shape) in (2, 3) and
        image.dtype in (np.uint8, np.float32, np.float64)
    )



@dataclass
class A4DrawingInfo:
    """A4図面の情報"""
    width: int
    height: int
    dpi: int
    orientation: str
    is_valid_a4: bool
    scale_factor: float = 1.0
    quality_score: float = 0.0


class A4ImageProcessor:
    """A4図面の画像処理を行うクラス"""

    # A4サイズの定数（mm）
    A4_WIDTH_MM = 210
    A4_HEIGHT_MM = 297

    # 1インチのミリメートル数
    MM_PER_INCH = 25.4

    # 標準DPI
    STANDARD_DPI = 300
    # スキャナの解像度として信頼するDPIの範囲（範囲外は72・96などソフトウェアの既定値とみなす）
    MIN_DPI = 150
    MAX_DPI = 600

    # A4サイズの許容誤差（mm）
    SIZE_TOLERANCE_MM = 2  # より厳密な±2mm

    # アスペクト比の許容誤差（1%）
    RATIO_TOLERANCE = 0.01

    # AIへ送信する画像の長辺上限のデフォルト値（ピクセル）
    DEFAULT_MAX_UPLOAD_EDGE_PX = 4096

    # PNGがこのサイズを超える場合はJPEGで送信する（バイト）
    MAX_PNG_UPLOAD_BYTES = 10 * 1024 * 1024

    # JPEGで送信する場合の品質
    UPLOAD_JPEG_QUALITY = 90

    def __init__(self):
        self.logger = logging.getLogger(__name__)

    def get_page_count(self, file_path: str) -> int:
        """図面ファイルのページ数を取得する

        Args:
            file_path: 図面ファイルのパス

        Returns:
            int: ページ数（PDF・TIFF以外は常に1）

        Raises:
            ValueError: ファイルを読み込めない場合
        """
        suffix = Path(str(file_path)).suffix.lower()
        try:
            if suffix == PDF_SUFFIX:
                if not PDF_SUPPORT:
                    raise ValueError("PDF support is not available. Please install pdf2image package.")
                return int(pdf2image.pdfinfo_from_path(str(file_path))["Pages"])
            if suffix in TIFF_SUFFIXES:
                with Image.open(file_path) as img:
                    return int(getattr(img, "n_frames", 1))
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"ページ数を取得できませんでした: {file_path} ({e})") from e
        return 1

    def analyze_a4_drawing(self, file_path: str, page: int = 1) -> A4DrawingInfo:
        """A4図面を解析

        Args:
            file_path: 図面ファイルのパス
            page: 解析するページ番号（1始まり。PDF・TIFFのみ有効）
        """

        try:
            # 画像読み込み
            image = self._load_image(file_path, page)
            if image is None:
                raise ValueError("画像の読み込みに失敗しました")

            # 画像サイズ取得
            height, width = image.shape[:2]

            # DPI取得（信頼できるDPI情報がなければ、A4と仮定した解像度を推定する）
            dpi = self._resolve_dpi(file_path, width, height)

            # 向き判定
            orientation = "portrait" if height > width else "landscape"

            # A4サイズ判定
            is_valid_a4, scale_factor = self._check_a4_size(width, height, dpi)

            # 品質スコア計算
            quality_score = self._calculate_quality_score(image)

            return A4DrawingInfo(
                width=width,
                height=height,
                dpi=dpi,
                orientation=orientation,
                is_valid_a4=is_valid_a4,
                scale_factor=scale_factor,
                quality_score=quality_score
            )

        except Exception as e:
            self.logger.error(f"図面解析エラー: {e}")
            raise

    def prepare_image_for_upload(
        self,
        file_path: str,
        max_edge_px: Optional[int] = None,
        page: int = 1
    ) -> Tuple[bytes, str]:
        """AIへ送信するための画像データを作成する

        PDF・TIFFを含む対応形式を読み込み、長辺が上限を超える場合は縮小して
        PNG（サイズが大きい場合はJPEG）にエンコードする。

        Args:
            file_path: 図面ファイルのパス
            max_edge_px: 長辺の上限ピクセル数。None の場合はデフォルト値
            page: 使用するページ番号（1始まり。PDF・TIFFのみ有効）

        Returns:
            Tuple[bytes, str]: エンコード済み画像データとMIMEタイプ

        Raises:
            ValueError: 画像の読み込み・エンコードに失敗した場合
        """
        max_edge = max_edge_px or self.DEFAULT_MAX_UPLOAD_EDGE_PX

        image = self._load_image(file_path, page)
        if image is None:
            raise ValueError(f"画像の読み込みに失敗しました: {file_path}")

        image = ensure_uint8(image)
        height, width = image.shape[:2]
        longest_edge = max(height, width)

        if longest_edge > max_edge:
            scale = max_edge / longest_edge
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
            image = cv2.resize(image, new_size, interpolation=cv2.INTER_AREA)
            self.logger.debug(f"送信用に画像を縮小: {width}x{height} -> {new_size[0]}x{new_size[1]}")

        success, encoded = cv2.imencode('.png', image)
        if success and encoded.nbytes <= self.MAX_PNG_UPLOAD_BYTES:
            return encoded.tobytes(), 'image/png'

        # PNGが大きすぎる場合（写真スキャン等）はJPEGに切り替える
        success, encoded = cv2.imencode(
            '.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, self.UPLOAD_JPEG_QUALITY]
        )
        if not success:
            raise ValueError(f"画像のエンコードに失敗しました: {file_path}")
        return encoded.tobytes(), 'image/jpeg'

    def _load_image(self, file_path: str, page: int = 1) -> Optional[CVImage]:
        """画像を読み込み

        Args:
            file_path: 図面ファイルのパス
            page: 読み込むページ番号（1始まり。PDF・TIFFのみ有効）

        Returns:
            Optional[CVImage]: BGR形式の画像。読み込めない場合は None
        """

        try:
            file_path_obj = Path(str(file_path))
            suffix = file_path_obj.suffix.lower()

            if suffix == PDF_SUFFIX:
                if not PDF_SUPPORT:
                    raise ValueError("PDF support is not available. Please install pdf2image package.")

                # 指定ページを画像に変換
                pages = pdf2image.convert_from_path(
                    str(file_path_obj),
                    dpi=self.STANDARD_DPI,
                    first_page=page,
                    last_page=page
                )
                if not pages:
                    raise ValueError(f"PDFの{page}ページ目を変換できませんでした")
                image = cv2.cvtColor(np.array(pages[0].convert("RGB")), cv2.COLOR_RGB2BGR)
            elif suffix in TIFF_SUFFIXES:
                # 複数ページのTIFFに対応するためPILで読み込む
                with Image.open(file_path_obj) as img:
                    img.seek(page - 1)
                    image = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
            else:
                # 画像ファイルを直接読み込み
                image = cv2.imread(str(file_path_obj))

            if is_valid_image(image):
                return cast(ImageType, image)

            raise ValueError("画像の読み込みに失敗しました")

        except Exception as e:
            self.logger.error(f"画像読み込みエラー: {e}")
            return None

    def _read_dpi_metadata(self, file_path: str) -> Optional[int]:
        """画像ファイルに記録されているDPIを読み取る（記録がなければ None）"""

        try:
            with Image.open(file_path) as img:
                dpi = img.info.get('dpi')
                if dpi:
                    # PNGはピクセル/メートルで保存されるため 299.9994 のような値になる
                    return round(float(dpi[0]))
        except Exception:
            pass
        return None

    def _get_image_dpi(self, file_path: str) -> int:
        """画像のDPIを取得（記録がなければ標準DPI）"""

        return self._read_dpi_metadata(file_path) or self.STANDARD_DPI

    def _resolve_dpi(self, file_path: str, width: int, height: int) -> int:
        """A4判定に使うDPIを決める

        スキャナの解像度として妥当なDPI（MIN_DPI〜MAX_DPI）が記録されていればそれを使う。
        DPI情報がない画像や、72・96のようなソフトウェアの既定値しか入っていない画像は
        実寸が分からないため、長辺をA4の長辺とみなした解像度を推定する。この場合、
        A4かどうかは縦横比で判定することになる。

        Args:
            file_path: 図面ファイルのパス
            width: 画像の幅（ピクセル）
            height: 画像の高さ（ピクセル）

        Returns:
            int: A4判定に使うDPI
        """
        if Path(str(file_path)).suffix.lower() == PDF_SUFFIX:
            # PDFは標準DPIで画像化しているため、実寸が分かっている
            return self.STANDARD_DPI

        metadata_dpi = self._read_dpi_metadata(file_path)
        if metadata_dpi is not None and self.MIN_DPI <= metadata_dpi <= self.MAX_DPI:
            return metadata_dpi

        return max(1, round(max(width, height) * self.MM_PER_INCH / self.A4_HEIGHT_MM))

    def _check_a4_size(self, width: int, height: int, dpi: int) -> Tuple[bool, float]:
        """A4サイズかどうかを判定

        Args:
            width: 画像の幅（ピクセル）
            height: 画像の高さ（ピクセル）
            dpi: 画像の解像度

        Returns:
            Tuple[bool, float]: A4（縦または横、±SIZE_TOLERANCE_MM）かどうかと、A4に合わせる倍率
        """

        # 実際のサイズ（mm）
        actual_width_mm = width * self.MM_PER_INCH / dpi
        actual_height_mm = height * self.MM_PER_INCH / dpi

        # アスペクト比チェック（縦向き・横向きそれぞれのA4比率と比較する）
        actual_ratio = actual_width_mm / actual_height_mm
        portrait_a4_ratio = self.A4_WIDTH_MM / self.A4_HEIGHT_MM
        landscape_a4_ratio = self.A4_HEIGHT_MM / self.A4_WIDTH_MM

        # 縦向きと横向きの両方でチェック
        is_portrait_a4 = (
            abs(actual_width_mm - self.A4_WIDTH_MM) <= self.SIZE_TOLERANCE_MM and
            abs(actual_height_mm - self.A4_HEIGHT_MM) <= self.SIZE_TOLERANCE_MM and
            abs(actual_ratio - portrait_a4_ratio) <= self.RATIO_TOLERANCE
        )

        is_landscape_a4 = (
            abs(actual_width_mm - self.A4_HEIGHT_MM) <= self.SIZE_TOLERANCE_MM and
            abs(actual_height_mm - self.A4_WIDTH_MM) <= self.SIZE_TOLERANCE_MM and
            abs(actual_ratio - landscape_a4_ratio) <= self.RATIO_TOLERANCE
        )

        is_valid_a4 = is_portrait_a4 or is_landscape_a4

        # スケール係数計算
        if is_portrait_a4:
            scale_factor = self.A4_WIDTH_MM / actual_width_mm
        elif is_landscape_a4:
            scale_factor = self.A4_HEIGHT_MM / actual_width_mm
        else:
            # 近い方のアスペクト比に合わせる
            portrait_ratio = actual_width_mm / actual_height_mm
            landscape_ratio = actual_height_mm / actual_width_mm
            a4_ratio = self.A4_WIDTH_MM / self.A4_HEIGHT_MM

            if abs(portrait_ratio - a4_ratio) < abs(landscape_ratio - a4_ratio):
                scale_factor = self.A4_WIDTH_MM / actual_width_mm
            else:
                scale_factor = self.A4_HEIGHT_MM / actual_width_mm

        return is_valid_a4, scale_factor

    def _calculate_quality_score(self, image: CVImage) -> float:
        """画質スコアを計算"""

        try:
            # グレースケール変換
            if len(image.shape) == 3:
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            else:
                gray = image

            # コントラストスコア
            contrast_score = float(np.std(gray) / 128)

            # シャープネススコア
            laplacian = cv2.Laplacian(gray, cv2.CV_64F)
            sharpness_score = float(np.std(laplacian) / 128)

            # ノイズスコア（低いほど良い）
            noise_score = 1.0 - float(cv2.meanStdDev(gray)[1][0][0] / 128)

            # 最終スコア（0-1）
            quality_score = (contrast_score + sharpness_score + noise_score) / 3
            return min(max(quality_score, 0.0), 1.0)

        except Exception:
            return 0.5

