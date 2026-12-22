# src/core/agent.py

import base64
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import openai

from ..models.analysis_result import AnalysisResult, ExtractionResult, ProcessingMetrics, ExtractionMethod, FieldType
from ..models.drawing import (
    DrawingInfo, DrawingAnalysisRequest, ProductType, DrawingFormat,
    DrawingOrientation, DrawingQuality, DrawingDimensions
)
from ..models.template import DrawingTemplate
from ..utils.config import DEFAULT_MODEL, SystemConfig
from ..utils.database import DatabaseManager
from ..utils.image_processor import A4ImageProcessor, A4DrawingInfo


class DrawingAnalysisError(Exception):
    """図面解析に失敗したことを表す例外"""


# AIが返す抽出方法の表記ゆれを ExtractionMethod に対応付ける
_EXTRACTION_METHOD_ALIASES = {
    "ocr": ExtractionMethod.OCR,
    "ai": ExtractionMethod.AI_VISION,
    "ai_vision": ExtractionMethod.AI_VISION,
    "vision": ExtractionMethod.AI_VISION,
    "pattern": ExtractionMethod.PATTERN_MATCH,
    "pattern_match": ExtractionMethod.PATTERN_MATCH,
    "template": ExtractionMethod.TEMPLATE_BASED,
    "template_based": ExtractionMethod.TEMPLATE_BASED,
    "manual": ExtractionMethod.MANUAL,
}


def parse_json_response(content: str) -> Dict[str, Any]:
    """AIの応答テキストからJSONオブジェクトを取り出す

    コードフェンス（```json ... ```）や前後の説明文が付いていても解釈する。

    Args:
        content: AIの応答テキスト

    Returns:
        Dict[str, Any]: 解釈したJSONオブジェクト

    Raises:
        DrawingAnalysisError: JSONオブジェクトとして解釈できない場合
    """
    text = (content or "").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise DrawingAnalysisError("AIの応答にJSONオブジェクトが含まれていません")

    try:
        result = json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise DrawingAnalysisError(f"AIの応答をJSONとして解釈できませんでした: {e}") from e

    if not isinstance(result, dict):
        raise DrawingAnalysisError("AIの応答がJSONオブジェクトではありません")
    return result


def normalize_extraction_method(value: Any) -> ExtractionMethod:
    """AIが返した抽出方法を ExtractionMethod に変換する（不明な値は AI_VISION）"""
    key = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return _EXTRACTION_METHOD_ALIASES.get(key, ExtractionMethod.AI_VISION)


def normalize_field_type(value: Any) -> FieldType:
    """AIが返したフィールドタイプを FieldType に変換する（不明な値は TEXT）"""
    try:
        return FieldType(str(value or "").strip().lower())
    except ValueError:
        return FieldType.TEXT


def normalize_confidence(value: Any) -> float:
    """AIが返した信頼度を 0.0〜1.0 の数値に変換する（数値でない場合は 0.0）"""
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(max(confidence, 0.0), 1.0)


class DrawingAnalysisAgent:
    """A4図面解析エージェント"""
    
    # テンプレートを採用する類似度の下限
    TEMPLATE_SIMILARITY_THRESHOLD = 0.75
    
    # テンプレートを使用して解析した場合のテンプレート信頼度
    TEMPLATE_CONFIDENCE = 0.9
    
    def __init__(
        self,
        api_key: Optional[str],
        database_path: str = "database/drawing_analysis.db",
        model: str = DEFAULT_MODEL,
        max_output_tokens: int = SystemConfig.DEFAULT_CONFIG['openai']['max_tokens'],
        temperature: Optional[float] = None,
        image_detail: str = SystemConfig.DEFAULT_CONFIG['openai']['image_detail'],
        timeout_seconds: float = SystemConfig.DEFAULT_CONFIG['openai']['timeout_seconds'],
        max_upload_edge_px: Optional[int] = None,
        default_fields: Optional[List[str]] = None,
        client: Optional[Any] = None
    ):
        """初期化
        
        Args:
            api_key: OpenAI APIキー（client を渡す場合は不要）
            database_path: 解析結果を保存するSQLiteデータベースのパス
            model: 解析に使用する画像入力対応モデル
            max_output_tokens: 出力トークン上限（推論トークンを含む）
            temperature: サンプリング温度。None の場合はモデルのデフォルト値を使う
            image_detail: 画像の解像度指定（low / high / auto / original）
            timeout_seconds: APIリクエストのタイムアウト秒数
            max_upload_edge_px: 送信画像の長辺上限。None の場合は画像処理側のデフォルト値
            default_fields: 対象フィールドの指定がない場合に抽出するフィールド
            client: OpenAIクライアント（テスト時などに差し替える）
        """
        self.client = client or openai.OpenAI(api_key=api_key, timeout=timeout_seconds)
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.image_detail = image_detail
        self.max_upload_edge_px = max_upload_edge_px
        self.default_fields = list(default_fields or [])
        self.db_manager = DatabaseManager(database_path)
        self.image_processor = A4ImageProcessor()
        self.logger = logging.getLogger(__name__)
        
        # A4図面専用のベースプロンプト
        self.base_prompt = """
あなたはA4図面の専門解析AIです。以下の特徴を理解して解析してください：

## A4図面の特徴
- サイズ: 210×297mm（縦向き）または 297×210mm（横向き）
- 日本の製図規格（JIS）に準拠
- 一般的な図面枠とタイトルブロック配置
- 標準的な寸法記入方法

## 抽出対象情報
1. **識別情報**: 部品番号、製品番号、図面番号
2. **寸法情報**: 長さ、幅、高さ、直径、角度
3. **材質情報**: 材料名、材質記号、規格
4. **仕様情報**: 表面処理、精度、公差
5. **管理情報**: 作成者、承認者、作成日、改訂

## 出力形式
説明文やコードブロックを付けず、以下の構造のJSONオブジェクトのみを返してください：

{
  "orientation": "portrait" または "landscape",
  "drawing_type": "機械部品" | "電気部品" | "組立図" | "配線図" | "その他",
  "extracted_data": {
    "フィールド名": {
      "value": "抽出された値",
      "confidence": 0.0〜1.0の信頼度,
      "position": {"x": x座標, "y": y座標, "width": 幅, "height": 高さ} または null,
      "extraction_method": "ocr" | "ai_vision" | "pattern_match",
      "field_type": "text" | "number" | "dimension" | "date" | "boolean" | "list"
    }
  },
  "quality_assessment": {
    "image_quality": 0.0〜1.0,
    "text_clarity": 0.0〜1.0,
    "completeness": 0.0〜1.0
  }
}

## 注意点
- A4サイズの制約内での標準的な配置を考慮
- 日本語の図面文字を正確に認識
- 寸法線と寸法値の関連性を理解
- 信頼度は慎重に評価（不明確な場合は低く設定）
- 図面から読み取れないフィールドは value を null、confidence を 0.0 にする（推測で埋めない）
"""
    
    def analyze_drawing(self, image_path: str, request: Optional[DrawingAnalysisRequest] = None, **options) -> AnalysisResult:
        """A4図面を解析する
        
        Args:
            image_path: 解析する図面のパス（PNG / JPEG / TIFF / PDF）
            request: 解析リクエストの詳細設定。None の場合は図面から自動作成
            **options: request を自動作成する場合の DrawingAnalysisRequest のオプション
            
        Returns:
            AnalysisResult: 抽出されたデータと解析メトリクス
            
        Raises:
            FileNotFoundError: 図面ファイルが存在しない場合
            DrawingAnalysisError: 画像処理またはAI解析に失敗した場合
        """
        
        start_time = time.time()
        processing_metrics = ProcessingMetrics()
        
        if not Path(image_path).is_file():
            self.logger.error(f"図面ファイルが見つかりません: {image_path}")
            raise FileNotFoundError(f"図面ファイルが見つかりません: {image_path}")
        
        try:
            self.logger.info(f"図面解析開始: {image_path} (model={self.model})")
            
            # 1. A4図面の前処理
            preprocessing_start = time.time()
            drawing_info = self.image_processor.analyze_a4_drawing(image_path)
            if not drawing_info.is_valid_a4:
                self.logger.warning(f"A4サイズとして検証できない図面です: {image_path}")
            processing_metrics.image_preprocessing_time = time.time() - preprocessing_start
            
            # 2. リクエスト情報の処理
            if request is None:
                request = self._create_request(image_path, drawing_info, options)
            
            # 3. 既存テンプレートの検索
            template = None
            if request.use_template:
                template = self._find_matching_template(image_path, request.product_type)
                if template:
                    self.logger.info(f"マッチするテンプレートを発見: {template.template_id}")
            
            # 4. AI解析実行
            ai_start = time.time()
            if template:
                results = self._analyze_with_template(image_path, template, request, processing_metrics)
            else:
                results = self._analyze_without_template(image_path, request, processing_metrics)
            processing_metrics.ai_analysis_time = time.time() - ai_start
            
            # 5. 後処理
            post_start = time.time()
            analysis_result = self._post_process_results(results, drawing_info, request, template)
            processing_metrics.post_processing_time = time.time() - post_start
            
            # 6. 処理メトリクス設定
            processing_metrics.processing_time = time.time() - start_time
            analysis_result.processing_metrics = processing_metrics
            
            # 7. 結果保存
            self._save_analysis_result(analysis_result)
            
            self.logger.info(f"図面解析完了: {processing_metrics.processing_time:.2f}秒")
            return analysis_result
            
        except DrawingAnalysisError as e:
            self.logger.error(f"図面解析エラー: {e}")
            raise
        except openai.APIError as e:
            self.logger.error(f"OpenAI APIエラー: {e}")
            raise DrawingAnalysisError(f"OpenAI APIエラー: {e}") from e
        except ValueError as e:
            self.logger.error(f"図面解析エラー: {e}")
            raise DrawingAnalysisError(str(e)) from e
    
    def _create_request(
        self,
        image_path: str,
        drawing_info: A4DrawingInfo,
        options: Dict[str, Any]
    ) -> DrawingAnalysisRequest:
        """図面の情報から解析リクエストを作成する"""
        
        path = Path(image_path)
        return DrawingAnalysisRequest(
            drawing_info=DrawingInfo(
                file_path=image_path,
                file_name=path.name,
                file_size=path.stat().st_size,
                file_format=DrawingFormat.from_path(path),
                dimensions=DrawingDimensions(
                    width=drawing_info.width,
                    height=drawing_info.height,
                    dpi=drawing_info.dpi
                ),
                orientation=DrawingOrientation(drawing_info.orientation),
                quality=DrawingQuality(
                    image_quality=drawing_info.quality_score,
                    text_clarity=drawing_info.quality_score,
                    line_sharpness=drawing_info.quality_score,
                    noise_level=1.0 - drawing_info.quality_score
                )
            ),
            **options
        )
    
    def save_learning_data(self, edited_results: Dict[str, Any], template_id: Optional[str] = None) -> bool:
        """学習データを保存"""
        
        try:
            # 学習データ形式に変換
            learning_data = {
                'template_id': template_id,
                'edited_results': edited_results,
                'created_at': datetime.now().isoformat()
            }
            
            # データベースに保存
            self.db_manager.save_learning_data(learning_data)
            
            # テンプレート更新
            if template_id:
                self._update_template_from_learning(template_id, edited_results)
            
            return True
        
        except Exception as e:
            self.logger.error(f"学習データ保存エラー: {e}")
            return False
    
    def get_analysis_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        """解析履歴を取得"""
        
        try:
            with self.db_manager.get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                SELECT result_id, drawing_path, template_id, product_type,
                       confidence_score, processing_time, created_at
                FROM analysis_results
                ORDER BY created_at DESC
                LIMIT ?
                """, (limit,))
                
                history = []
                for row in cursor.fetchall():
                    history.append({
                        'result_id': row[0],
                        'drawing_path': row[1],
                        'template_id': row[2],
                        'product_type': row[3],
                        'confidence_score': row[4],
                        'processing_time': row[5],
                        'created_at': row[6]
                    })
                
                return history
        
        except Exception as e:
            self.logger.error(f"解析履歴取得エラー: {e}")
            return []
    
    def get_batch_history(self, limit: int = 100) -> List[Dict[str, Any]]:
        """バッチ処理履歴を取得"""
        
        try:
            return self.db_manager.get_batch_history(limit)
        
        except Exception as e:
            self.logger.error(f"バッチ履歴取得エラー: {e}")
            return []
    
    def get_batch_statistics(self) -> Dict[str, Any]:
        """バッチ処理統計を取得"""
        
        try:
            stats = self.db_manager.get_batch_statistics()
            
            # 時系列データ取得
            time_series = self.db_manager.get_batch_time_series()
            if time_series:
                stats['time_series_data'] = time_series
            
            # 処理時間分布取得
            processing_times = self.db_manager.get_processing_time_distribution()
            if processing_times:
                stats['processing_times'] = processing_times
            
            # エラータイプ分析
            error_types = self.db_manager.get_error_type_distribution()
            if error_types:
                stats['error_types'] = error_types
            
            return stats
        
        except Exception as e:
            self.logger.error(f"バッチ統計取得エラー: {e}")
            return {}
    
    def _find_matching_template(self, image_path: str, product_type: Optional[ProductType]) -> Optional[DrawingTemplate]:
        """マッチするテンプレートを検索"""
        
        try:
            # データベースからテンプレートを検索（なければ画像特徴量の抽出は不要）
            product_type_str = product_type.value if product_type else None
            templates = self.db_manager.get_templates_by_type(product_type_str)
            
            if not templates:
                return None
            
            # 画像特徴量を抽出
            features = self.image_processor.extract_layout_features(image_path)
            
            best_match = None
            best_similarity = 0.0
            
            for template_data in templates:
                # テンプレートオブジェクトに変換
                template = DrawingTemplate.from_dict(template_data)
                
                # 簡易的な類似度計算（実際はより詳細な特徴量比較を行う）
                similarity = self._calculate_template_similarity(features, template.layout_features)
                
                if similarity > best_similarity and similarity > self.TEMPLATE_SIMILARITY_THRESHOLD:
                    best_similarity = similarity
                    best_match = template
            
            return best_match
            
        except Exception as e:
            self.logger.error(f"テンプレート検索エラー: {e}")
            return None
    
    def _calculate_template_similarity(self, features1: Dict[str, Any], features2: Dict[str, Any]) -> float:
        """テンプレート類似度を計算"""
        
        try:
            # 基本的な特徴量比較
            score = 0.0
            total_weight = 0.0
            
            # 輪郭数の類似度
            if 'contour_count' in features1 and 'contour_count' in features2:
                diff = abs(features1['contour_count'] - features2['contour_count'])
                max_count = max(features1['contour_count'], features2['contour_count'], 1)
                score += (1.0 - diff / max_count) * 0.3
                total_weight += 0.3
            
            # 水平線・垂直線の類似度
            for line_type in ['horizontal_lines', 'vertical_lines']:
                if line_type in features1 and line_type in features2:
                    diff = abs(features1[line_type] - features2[line_type])
                    max_lines = max(features1[line_type], features2[line_type], 1)
                    score += (1.0 - diff / max_lines) * 0.2
                    total_weight += 0.2
            
            # レイアウト複雑度の類似度
            if 'layout_complexity' in features1 and 'layout_complexity' in features2:
                diff = abs(features1['layout_complexity'] - features2['layout_complexity'])
                score += (1.0 - diff) * 0.3
                total_weight += 0.3
            
            return score / total_weight if total_weight > 0 else 0.0
            
        except Exception:
            return 0.0
    
    def _analyze_with_template(
        self,
        image_path: str,
        template: DrawingTemplate,
        request: DrawingAnalysisRequest,
        processing_metrics: ProcessingMetrics
    ) -> Dict[str, Any]:
        """テンプレートを使用した解析"""
        
        # テンプレート専用プロンプト
        template_prompt = f"""
{self.base_prompt}

## テンプレート情報
テンプレート名: {template.template_name}
製品タイプ: {template.product_type.value}
図面向き: {template.orientation.value}

## 抽出対象フィールド
{template.generate_extraction_prompt()}

## 注意事項
- このテンプレートの学習データに基づいて解析してください
- フィールドの想定位置を考慮してください
- テンプレートで定義された信頼度閾値: {template.confidence_threshold}
"""
        
        try:
            result = self._request_analysis(template_prompt, image_path, processing_metrics)
            result['template_id'] = template.template_id
            result['template_confidence'] = self.TEMPLATE_CONFIDENCE
            return result
            
        except (DrawingAnalysisError, openai.APIError) as e:
            self.logger.warning(f"テンプレート解析エラー、テンプレートなしで再解析します: {e}")
            return self._analyze_without_template(image_path, request, processing_metrics)
    
    def _analyze_without_template(
        self,
        image_path: str,
        request: DrawingAnalysisRequest,
        processing_metrics: ProcessingMetrics
    ) -> Dict[str, Any]:
        """テンプレートなしの新規解析"""
        
        target_fields = request.target_fields or self.default_fields
        if target_fields:
            target_fields_text = (
                f"{', '.join(target_fields)}\n"
                "（上記を必ず extracted_data に含め、図面に他の重要な情報があれば追加で抽出する）"
            )
        else:
            target_fields_text = '全フィールド'
        
        # 新規解析プロンプト
        analysis_prompt = f"""
{self.base_prompt}

## 解析リクエスト情報
製品タイプ: {request.product_type.value if request.product_type else '不明'}
高精度モード: {request.high_precision_mode}
寸法抽出: {request.extract_dimensions}
材質抽出: {request.extract_materials}
仕様抽出: {request.extract_specifications}

## 対象フィールド
{target_fields_text}

## 解析手順
1. 図面の向きと種類を判定
2. 図面枠とタイトルブロックを特定
3. 主要な図形・形状を認識
4. テキスト領域を特定して文字認識
5. 寸法線と寸法値を抽出
6. 材質・仕様情報を特定
7. 各フィールドの信頼度を評価

信頼度閾値: {request.confidence_threshold}
"""
        
        result = self._request_analysis(analysis_prompt, image_path, processing_metrics)
        result['is_new_analysis'] = True
        result['template_id'] = None
        return result
    
    def _request_analysis(
        self,
        prompt: str,
        image_path: str,
        processing_metrics: ProcessingMetrics
    ) -> Dict[str, Any]:
        """図面画像とプロンプトをAIに送信し、JSON形式の解析結果を取得する
        
        Args:
            prompt: 解析プロンプト
            image_path: 図面ファイルのパス
            processing_metrics: API呼び出し回数・使用トークン数を加算するメトリクス
            
        Returns:
            Dict[str, Any]: AIが返した解析結果
            
        Raises:
            DrawingAnalysisError: 応答が空・途中で打ち切られた・JSONとして解釈できない場合
        """
        
        request_params: Dict[str, Any] = {
            'model': self.model,
            'messages': [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": self._encode_image(image_path),
                                "detail": self.image_detail
                            }
                        }
                    ]
                }
            ],
            'max_completion_tokens': self.max_output_tokens,
            'response_format': {"type": "json_object"}
        }
        # 推論モデルは温度の変更を受け付けないため、明示的に設定された場合のみ送信する
        if self.temperature is not None:
            request_params['temperature'] = self.temperature
        
        try:
            response = self.client.chat.completions.create(**request_params)
        except openai.BadRequestError as e:
            if 'temperature' not in request_params or getattr(e, 'param', None) != 'temperature':
                raise
            # 推論モデルに温度を指定した場合（旧設定ファイルの引き継ぎ等）はデフォルト値で再実行する
            self.logger.warning(
                f"モデル {self.model} は temperature の指定に対応していないため、"
                "モデルのデフォルト値で再実行します（config.yaml の openai.temperature を削除してください）"
            )
            del request_params['temperature']
            response = self.client.chat.completions.create(**request_params)
        
        processing_metrics.api_calls += 1
        usage = getattr(response, 'usage', None)
        if usage is not None:
            processing_metrics.tokens_used += getattr(usage, 'total_tokens', 0) or 0
        
        choice = response.choices[0]
        content = choice.message.content
        
        if choice.finish_reason == 'length':
            raise DrawingAnalysisError(
                "AIの応答が出力トークン上限で打ち切られました。"
                "config.yaml の openai.max_tokens を増やしてください"
            )
        if not content:
            refusal = getattr(choice.message, 'refusal', None)
            raise DrawingAnalysisError(f"AIから解析結果が返されませんでした: {refusal or '応答が空です'}")
        
        return parse_json_response(content)
    
    def _post_process_results(self, raw_results: Dict[str, Any], drawing_info: A4DrawingInfo, 
                            request: DrawingAnalysisRequest, template: Optional[DrawingTemplate]) -> AnalysisResult:
        """結果の後処理"""
        
        extracted_data = {}
        
        # 抽出データの変換
        raw_fields = raw_results.get('extracted_data')
        if not isinstance(raw_fields, dict):
            raw_fields = {}
        
        for field_name, field_data in raw_fields.items():
            
            # 値だけが返された場合も同じ形式で扱う
            if not isinstance(field_data, dict):
                field_data = {'value': field_data}
            
            value = field_data.get('value')
            position = field_data.get('position')
            raw_value = field_data.get('raw_value')
            
            # ExtractionResult オブジェクトに変換
            extraction_result = ExtractionResult(
                field_name=field_name,
                value='' if value is None else value,
                confidence=normalize_confidence(field_data.get('confidence')) if value is not None else 0.0,
                position=position if isinstance(position, dict) else None,
                extraction_method=normalize_extraction_method(field_data.get('extraction_method')),
                field_type=normalize_field_type(field_data.get('field_type')),
                raw_value=None if raw_value is None else str(raw_value)
            )
            
            # テンプレートによるバリデーション
            if template and field_name in template.fields:
                template_field = template.fields[field_name]
                is_valid, errors = template_field.validate_value(extraction_result.value)
                extraction_result.validation_status = "valid" if is_valid else "invalid"
                if errors:
                    extraction_result.notes = "; ".join(errors)
            
            extracted_data[field_name] = extraction_result
        
        # A4情報の追加
        a4_info = {
            'orientation': drawing_info.orientation,
            'is_valid_a4': drawing_info.is_valid_a4,
            'dpi': drawing_info.dpi,
            'scale_factor': drawing_info.scale_factor,
            'width': drawing_info.width,
            'height': drawing_info.height
        }
        
        # AnalysisResult オブジェクト作成
        analysis_result = AnalysisResult(
            drawing_path=request.drawing_info.file_path,
            extracted_data=extracted_data,
            template_id=template.template_id if template else None,
            product_type=request.product_type.value if request.product_type else None,
            a4_info=a4_info,
            metadata={
                'model': self.model,
                'drawing_type': raw_results.get('drawing_type'),
                'request_options': request.to_dict(),
                'raw_results': raw_results,
                'quality_assessment': raw_results.get('quality_assessment', {})
            }
        )
        
        return analysis_result
    
    def _save_analysis_result(self, analysis_result: AnalysisResult):
        """解析結果をデータベースに保存"""
        
        try:
            # データベース保存用の辞書に変換
            result_data = {
                'drawing_path': analysis_result.drawing_path,
                'template_id': analysis_result.template_id,
                'product_type': analysis_result.product_type,
                'extracted_data': {
                    name: result.to_dict() 
                    for name, result in analysis_result.extracted_data.items()
                },
                'confidence_score': analysis_result.confidence_score,
                'processing_time': analysis_result.processing_metrics.processing_time,
                'a4_info': analysis_result.a4_info
            }
            
            result_id = self.db_manager.save_analysis_result(result_data)
            analysis_result.result_id = str(result_id)  # 文字列に変換
            
            # テンプレート使用統計の更新
            if analysis_result.template_id:
                # テンプレート統計更新（簡略化）
                self.db_manager.record_system_metric(
                    'template_usage',
                    analysis_result.confidence_score,
                    {
                        'template_id': analysis_result.template_id,
                        'field_count': len(analysis_result.extracted_data),
                        'processing_time': analysis_result.processing_metrics.processing_time
                    }
                )
            
        except Exception as e:
            self.logger.error(f"解析結果保存エラー: {e}")
    
    def _encode_image(self, image_path: str) -> str:
        """図面をAIへ送信できるdata URL（base64）に変換する"""
        
        image_bytes, mime_type = self.image_processor.prepare_image_for_upload(
            image_path, self.max_upload_edge_px
        )
        encoded = base64.b64encode(image_bytes).decode('utf-8')
        return f"data:{mime_type};base64,{encoded}"
    
    def _update_template_from_learning(self, template_id: str, edited_results: Dict[str, Any]):
        """学習データからテンプレートを更新"""
        
        try:
            template = self.db_manager.get_template(template_id)
            if not template:
                return
            
            # フィールド位置の更新
            for field_name, field_data in edited_results.items():
                if field_name in template['fields']:
                    template['fields'][field_name]['position'] = field_data.get('position')
                    template['fields'][field_name]['confidence_threshold'] = field_data.get('confidence', 0.7)
            
            # テンプレート更新
            self.db_manager.update_template(template_id, template)
            
        except Exception as e:
            self.logger.error(f"テンプレート更新エラー: {e}")

def create_agent_from_config(config: SystemConfig) -> DrawingAnalysisAgent:
    """設定からエージェントを作成する
    
    Args:
        config: システム設定
        
    Returns:
        DrawingAnalysisAgent: 設定を反映した解析エージェント
        
    Raises:
        ValueError: OpenAI APIキーが設定されていない場合
    """
    
    openai_config = config.get_openai_config()
    database_config = config.get_database_config()
    image_config = config.get_image_config()
    
    api_key = openai_config['api_key']
    if not api_key:
        raise ValueError(
            "OpenAI APIキーが設定されていません。"
            "環境変数 OPENAI_API_KEY または config.yaml の openai.api_key を設定してください"
        )
    
    return DrawingAnalysisAgent(
        api_key=api_key,
        database_path=database_config['path'],
        model=openai_config['model'],
        max_output_tokens=openai_config['max_tokens'],
        temperature=openai_config['temperature'],
        image_detail=openai_config['image_detail'],
        timeout_seconds=openai_config['timeout_seconds'],
        max_upload_edge_px=image_config['max_upload_edge_px'],
        default_fields=config.get('extraction.default_fields', [])
    )
