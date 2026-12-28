# src/models/analysis_result.py

from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
import json

def _utc_text_to_local(timestamp: str) -> datetime:
    """SQLiteのUTCタイムスタンプ文字列をローカル時刻に変換"""
    utc_time = datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc)
    return utc_time.astimezone().replace(tzinfo=None)


class ExtractionMethod(Enum):
    """抽出方法"""
    OCR = "ocr"
    AI_VISION = "ai_vision"
    PATTERN_MATCH = "pattern_match"
    TEMPLATE_BASED = "template_based"
    MANUAL = "manual"

class FieldType(Enum):
    """フィールドタイプ"""
    TEXT = "text"
    NUMBER = "number"
    DIMENSION = "dimension"
    DATE = "date"
    BOOLEAN = "boolean"
    LIST = "list"

@dataclass
class ExtractionResult:
    """個別フィールドの抽出結果"""
    field_name: str
    value: Any
    confidence: float
    position: Optional[Dict[str, int]] = None  # {'x': x, 'y': y, 'width': w, 'height': h}
    extraction_method: ExtractionMethod = ExtractionMethod.AI_VISION
    field_type: FieldType = FieldType.TEXT
    raw_value: Optional[str] = None  # OCR等の生の抽出値
    validation_status: str = "unknown"  # valid, invalid, warning, unknown
    notes: Optional[str] = None
    # 人が確認・修正する前にAIが返していた値と信頼度（未確認の場合は None）
    original_value: Optional[str] = None
    original_confidence: Optional[float] = None

    @property
    def value_text(self) -> str:
        """値をテキストとして取得（値がない場合は空文字）"""
        return '' if self.value is None else str(self.value)

    @property
    def is_verified(self) -> bool:
        """人が確認済み（そのまま承認、または修正）かどうか"""
        return self.extraction_method == ExtractionMethod.MANUAL

    @property
    def is_corrected(self) -> bool:
        """人がAIの値を修正したかどうか（AIの値が誤っていた、または抜けていた）"""
        return self.original_value is not None and self.original_value != self.value_text

    @property
    def ai_confidence(self) -> float:
        """AIが返した信頼度（人が確認した後も元の値を返す）"""
        return self.confidence if self.original_confidence is None else self.original_confidence

    def mark_verified(self, new_value: Optional[Any] = None) -> None:
        """人が確認した値として記録する

        初めて確認されたときに、AIが返していた値と信頼度を保存する。

        Args:
            new_value: 修正後の値。None の場合は現在の値をそのまま承認する
        """
        if self.original_value is None:
            self.original_value = self.value_text
            self.original_confidence = self.confidence
        if new_value is not None:
            self.value = new_value
        self.extraction_method = ExtractionMethod.MANUAL
        self.confidence = 1.0  # 人が確認した値は最高信頼度

    @property
    def is_high_confidence(self) -> bool:
        """高信頼度かどうか"""
        return self.confidence >= 0.8

    @property
    def is_valid(self) -> bool:
        """有効な値かどうか"""
        return self.validation_status == "valid"

    def to_dict(self) -> Dict[str, Any]:
        """辞書形式に変換"""
        return {
            'field_name': self.field_name,
            'value': self.value,
            'confidence': self.confidence,
            'position': self.position,
            'extraction_method': self.extraction_method.value,
            'field_type': self.field_type.value,
            'raw_value': self.raw_value,
            'validation_status': self.validation_status,
            'notes': self.notes,
            'original_value': self.original_value,
            'original_confidence': self.original_confidence,
            'is_high_confidence': self.is_high_confidence,
            'is_valid': self.is_valid
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ExtractionResult':
        """辞書から作成"""
        return cls(
            field_name=data['field_name'],
            value=data['value'],
            confidence=data['confidence'],
            position=data.get('position'),
            extraction_method=ExtractionMethod(data.get('extraction_method', 'ai_vision')),
            field_type=FieldType(data.get('field_type', 'text')),
            raw_value=data.get('raw_value'),
            validation_status=data.get('validation_status', 'unknown'),
            notes=data.get('notes'),
            original_value=data.get('original_value'),
            original_confidence=data.get('original_confidence')
        )

@dataclass
class QualityMetrics:
    """品質メトリクス"""
    overall_confidence: float = 0.0
    high_confidence_fields: int = 0
    total_fields: int = 0
    extraction_completeness: float = 0.0  # 期待フィールド数に対する割合
    validation_pass_rate: float = 0.0

    @property
    def confidence_distribution(self) -> Dict[str, int]:
        """信頼度分布"""
        # 実装では各信頼度レンジのカウントを返す
        return {
            'high': self.high_confidence_fields,
            'medium': max(0, self.total_fields - self.high_confidence_fields),
            'low': 0
        }

    def to_dict(self) -> Dict[str, Any]:
        """辞書形式に変換"""
        return {
            'overall_confidence': self.overall_confidence,
            'high_confidence_fields': self.high_confidence_fields,
            'total_fields': self.total_fields,
            'extraction_completeness': self.extraction_completeness,
            'validation_pass_rate': self.validation_pass_rate,
            'confidence_distribution': self.confidence_distribution
        }

@dataclass
class ProcessingMetrics:
    """処理メトリクス"""
    processing_time: float = 0.0
    api_calls: int = 0
    tokens_used: int = 0
    image_preprocessing_time: float = 0.0
    ai_analysis_time: float = 0.0
    post_processing_time: float = 0.0

    @property
    def total_time(self) -> float:
        """総処理時間"""
        return (self.image_preprocessing_time +
                self.ai_analysis_time +
                self.post_processing_time)

    def to_dict(self) -> Dict[str, Any]:
        """辞書形式に変換"""
        return {
            'processing_time': self.processing_time,
            'api_calls': self.api_calls,
            'tokens_used': self.tokens_used,
            'image_preprocessing_time': self.image_preprocessing_time,
            'ai_analysis_time': self.ai_analysis_time,
            'post_processing_time': self.post_processing_time,
            'total_time': self.total_time
        }

@dataclass
class AnalysisResult:
    """図面解析結果"""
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

    def __post_init__(self):
        """初期化後の処理"""
        if not self.result_id:
            self.result_id = f"result_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"

        # 品質メトリクスを計算
        self._calculate_quality_metrics()

    def _calculate_quality_metrics(self):
        """品質メトリクスを計算

        総合信頼度は値が抽出できたフィールドだけの平均とする（図面に記載のない
        フィールドは信頼度0で返るため、含めると読み取りの質と無関係に下がってしまう）。
        """
        if not self.extracted_data:
            return

        extracted = [
            result for result in self.extracted_data.values()
            if result.value is not None and str(result.value).strip() != ''
        ]
        confidences = [result.confidence for result in extracted]
        high_conf_count = sum(1 for c in confidences if c >= 0.8)
        valid_count = sum(1 for result in self.extracted_data.values() if result.is_valid)

        self.quality_metrics = QualityMetrics(
            overall_confidence=sum(confidences) / len(confidences) if confidences else 0.0,
            high_confidence_fields=high_conf_count,
            total_fields=len(self.extracted_data),
            extraction_completeness=len(extracted) / len(self.extracted_data),
            validation_pass_rate=valid_count / len(self.extracted_data)
        )

    @property
    def page(self) -> int:
        """図面ファイル内のページ番号（1始まり）"""
        return int(self.a4_info.get('page') or 1)

    @property
    def drawing_name(self) -> str:
        """表示用の図面名（複数ページのファイルはページ番号付き）"""
        name = Path(self.drawing_path).name
        if int(self.a4_info.get('page_count') or 1) > 1:
            return f"{name} (p.{self.page})"
        return name

    @property
    def is_successful(self) -> bool:
        """解析が成功したかどうか"""
        return (self.quality_metrics.overall_confidence >= 0.6 and
                len(self.extracted_data) > 0)

    @property
    def confidence_score(self) -> float:
        """総合信頼度スコア"""
        return self.quality_metrics.overall_confidence

    def get_field_value(self, field_name: str) -> Any:
        """フィールド値を取得"""
        if field_name in self.extracted_data:
            return self.extracted_data[field_name].value
        return None

    def get_high_confidence_fields(self) -> Dict[str, ExtractionResult]:
        """高信頼度フィールドを取得"""
        return {
            name: result for name, result in self.extracted_data.items()
            if result.is_high_confidence
        }

    def get_low_confidence_fields(self) -> Dict[str, ExtractionResult]:
        """低信頼度フィールドを取得"""
        return {
            name: result for name, result in self.extracted_data.items()
            if not result.is_high_confidence
        }

    def update_field(self, field_name: str, new_value: Any, notes: str = None):
        """フィールド値を更新"""
        if field_name in self.extracted_data:
            self.extracted_data[field_name].mark_verified(new_value)
            if notes:
                self.extracted_data[field_name].notes = notes

            # 品質メトリクス再計算
            self._calculate_quality_metrics()

    def apply_edits(self, edited_values: Dict[str, Any]) -> List[str]:
        """ユーザーが編集した値をまとめて反映する

        現在の値と異なるフィールドだけを手動修正として更新する。

        Args:
            edited_values: フィールド名 -> 編集後の値

        Returns:
            List[str]: 値が変更されたフィールド名
        """
        changed_fields = []
        for field_name, new_value in edited_values.items():
            current = self.extracted_data.get(field_name)
            if current is None:
                continue
            new_text = '' if new_value is None else str(new_value)
            current_text = '' if current.value is None else str(current.value)
            if new_text != current_text:
                self.update_field(field_name, new_text)
                changed_fields.append(field_name)
        return changed_fields

    def mark_verified(self) -> List[str]:
        """すべてのフィールドを、現在の値のまま人が確認済みとして記録する

        図面と見比べて問題がなかったときに使う。確認済みのフィールドは「要確認」から外れ、
        フィールド別の正解率の集計対象になる。

        Returns:
            List[str]: 新たに確認済みになったフィールド名
        """
        newly_verified = []
        for field_name, extraction_result in self.extracted_data.items():
            if not extraction_result.is_verified:
                extraction_result.mark_verified()
                newly_verified.append(field_name)

        self._calculate_quality_metrics()
        return newly_verified

    @property
    def is_fully_verified(self) -> bool:
        """すべてのフィールドが人によって確認済みかどうか"""
        return bool(self.extracted_data) and all(
            extraction_result.is_verified for extraction_result in self.extracted_data.values()
        )

    def add_field(self, field_name: str, value: Any, confidence: float = 1.0):
        """新しいフィールドを追加"""
        self.extracted_data[field_name] = ExtractionResult(
            field_name=field_name,
            value=value,
            confidence=confidence,
            extraction_method=ExtractionMethod.MANUAL
        )

        # 品質メトリクス再計算
        self._calculate_quality_metrics()

    def remove_field(self, field_name: str):
        """フィールドを削除"""
        if field_name in self.extracted_data:
            del self.extracted_data[field_name]
            # 品質メトリクス再計算
            self._calculate_quality_metrics()

    def to_dict(self) -> Dict[str, Any]:
        """辞書形式に変換"""
        return {
            'result_id': self.result_id,
            'drawing_path': self.drawing_path,
            'extracted_data': {
                name: result.to_dict()
                for name, result in self.extracted_data.items()
            },
            'template_id': self.template_id,
            'product_type': self.product_type,
            'quality_metrics': self.quality_metrics.to_dict(),
            'processing_metrics': self.processing_metrics.to_dict(),
            'a4_info': self.a4_info,
            'metadata': self.metadata,
            'created_at': self.created_at.isoformat(),
            'is_successful': self.is_successful,
            'confidence_score': self.confidence_score
        }

    def to_json(self) -> str:
        """JSON文字列に変換"""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'AnalysisResult':
        """辞書から作成"""
        extracted_data = {}
        for name, result_data in data.get('extracted_data', {}).items():
            extracted_data[name] = ExtractionResult.from_dict(result_data)

        quality_metrics = QualityMetrics(**data.get('quality_metrics', {}))
        processing_metrics = ProcessingMetrics(**data.get('processing_metrics', {}))

        created_at = datetime.fromisoformat(data['created_at']) if 'created_at' in data else datetime.now()

        return cls(
            result_id=data.get('result_id'),
            drawing_path=data['drawing_path'],
            extracted_data=extracted_data,
            template_id=data.get('template_id'),
            product_type=data.get('product_type'),
            quality_metrics=quality_metrics,
            processing_metrics=processing_metrics,
            a4_info=data.get('a4_info', {}),
            metadata=data.get('metadata', {}),
            created_at=created_at
        )

    @classmethod
    def from_record(cls, record: Dict[str, Any]) -> 'AnalysisResult':
        """データベースの解析履歴レコードから作成

        Args:
            record: DatabaseManager.get_analysis_results() が返すレコード
        """
        extracted_data = {
            name: ExtractionResult.from_dict({'field_name': name, **field_data})
            for name, field_data in (record.get('extracted_data') or {}).items()
        }
        created_at = record.get('created_at')
        result = cls(
            result_id=str(record['result_id']),
            drawing_path=record['drawing_path'],
            extracted_data=extracted_data,
            template_id=record.get('template_id'),
            product_type=record.get('product_type'),
            a4_info=record.get('a4_info') or {},
            created_at=_utc_text_to_local(created_at) if created_at else datetime.now()
        )
        result.processing_metrics.processing_time = record.get('processing_time') or 0.0
        return result

    @classmethod
    def from_json(cls, json_str: str) -> 'AnalysisResult':
        """JSON文字列から作成"""
        data = json.loads(json_str)
        return cls.from_dict(data)
