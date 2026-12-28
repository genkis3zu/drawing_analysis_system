# src/models/drawing.py

from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional
from datetime import datetime
from enum import Enum
from pathlib import Path

class DrawingOrientation(Enum):
    """図面の向き"""
    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"

class DrawingFormat(Enum):
    """図面のファイル形式"""
    PNG = "png"
    PDF = "pdf"
    JPEG = "jpeg"
    TIFF = "tiff"

    @classmethod
    def from_path(cls, file_path: Any) -> 'DrawingFormat':
        """ファイルパスの拡張子から形式を判定する

        Args:
            file_path: 図面ファイルのパス

        Returns:
            DrawingFormat: 対応するファイル形式

        Raises:
            ValueError: 対応していない拡張子の場合
        """
        suffix = Path(str(file_path)).suffix.lower().lstrip('.')
        suffix = _SUFFIX_ALIASES.get(suffix, suffix)
        try:
            return cls(suffix)
        except ValueError:
            raise ValueError(f"対応していないファイル形式です: .{suffix}") from None


# 同じ形式を指す拡張子の別名
_SUFFIX_ALIASES = {
    "jpg": "jpeg",
    "tif": "tiff",
}

class ProductType(Enum):
    """製品タイプ"""
    MECHANICAL_PART = "mechanical_part"
    ELECTRICAL_COMPONENT = "electrical_component"
    ASSEMBLY_DRAWING = "assembly_drawing"
    WIRING_DIAGRAM = "wiring_diagram"
    OTHER = "other"

@dataclass
class DrawingDimensions:
    """図面の寸法情報"""
    width: int
    height: int
    dpi: int

    @property
    def width_mm(self) -> float:
        """幅をmm単位で取得"""
        return (self.width / self.dpi) * 25.4

    @property
    def height_mm(self) -> float:
        """高さをmm単位で取得"""
        return (self.height / self.dpi) * 25.4

    @property
    def aspect_ratio(self) -> float:
        """アスペクト比を取得"""
        return self.width / self.height if self.height > 0 else 0

    @property
    def is_a4_size(self) -> bool:
        """A4サイズかどうか判定"""
        A4_RATIO = 297 / 210  # A4の縦横比
        ratio = max(self.aspect_ratio, 1/self.aspect_ratio)
        return abs(ratio - A4_RATIO) <= 0.1

@dataclass
class DrawingQuality:
    """図面の品質情報"""
    image_quality: float = 0.0  # 0.0-1.0
    text_clarity: float = 0.0   # 0.0-1.0
    line_sharpness: float = 0.0 # 0.0-1.0
    noise_level: float = 0.0    # 0.0-1.0 (低いほど良い)

    @property
    def overall_quality(self) -> float:
        """総合品質スコア"""
        return (self.image_quality + self.text_clarity + self.line_sharpness + (1 - self.noise_level)) / 4

@dataclass
class DrawingInfo:
    """図面の基本情報"""
    file_path: str
    file_name: str
    file_size: int
    file_format: DrawingFormat
    dimensions: DrawingDimensions
    orientation: DrawingOrientation
    quality: DrawingQuality
    created_at: datetime = field(default_factory=datetime.now)

    @property
    def file_size_mb(self) -> float:
        """ファイルサイズをMB単位で取得"""
        return self.file_size / (1024 * 1024)

    @property
    def is_high_quality(self) -> bool:
        """高品質かどうか判定"""
        return (self.quality.overall_quality >= 0.7 and
                self.dimensions.dpi >= 200 and
                self.dimensions.is_a4_size)

@dataclass
class DrawingAnalysisRequest:
    """図面解析リクエスト"""
    drawing_info: DrawingInfo
    product_type: Optional[ProductType] = None
    target_fields: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """辞書形式に変換"""
        return {
            'file_path': self.drawing_info.file_path,
            'product_type': self.product_type.value if self.product_type else None,
            'target_fields': self.target_fields
        }
