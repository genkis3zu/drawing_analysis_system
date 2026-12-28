# src/core/agent.py

import base64
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import openai

from ..models.analysis_result import AnalysisResult, ExtractionResult, ProcessingMetrics, ExtractionMethod, FieldType
from ..models.drawing import (
    DrawingInfo, DrawingAnalysisRequest, DrawingFormat,
    DrawingOrientation, DrawingQuality, DrawingDimensions
)
from ..utils.config import DEFAULT_MODEL, SystemConfig
from ..utils.database import DatabaseManager
from ..utils.image_processor import A4ImageProcessor, A4DrawingInfo


class DrawingAnalysisError(Exception):
    """図面解析に失敗したことを表す例外"""


# Structured Outputs のスキーマ名
RESPONSE_SCHEMA_NAME = "drawing_extraction"

# Structured Outputs を使わない場合の応答形式（JSONモード）
JSON_OBJECT_FORMAT = {"type": "json_object"}

# モデルが対応していない場合に外して再実行できる任意パラメータ
DROPPABLE_REQUEST_PARAMS = ("temperature", "reasoning_effort")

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


def build_response_schema() -> Dict[str, Any]:
    """Structured Outputs 用のJSONスキーマを作成する

    strict モードの制約（全プロパティ必須・additionalProperties 禁止）に合わせ、
    任意の値は null を許可する形で表現している。

    Returns:
        Dict[str, Any]: 図面抽出結果のJSONスキーマ
    """
    nullable_string = {"type": ["string", "null"]}
    field_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "フィールド名"},
            "value": {**nullable_string, "description": "抽出した値。図面から読み取れない場合は null"},
            "source_text": {**nullable_string, "description": "値の根拠となった図面上の表記の書き写し"},
            "confidence": {"type": "number", "description": "値の確からしさ（0〜1）"},
            "field_type": {"type": "string", "enum": [field_type.value for field_type in FieldType]}
        },
        "required": ["name", "value", "source_text", "confidence", "field_type"],
        "additionalProperties": False
    }
    return {
        "type": "object",
        "properties": {
            "orientation": {"type": "string", "enum": [o.value for o in DrawingOrientation]},
            "drawing_type": {"type": "string", "description": "図面の種類（機械部品、組立図など）"},
            "fields": {"type": "array", "items": field_schema},
            "notes": {**nullable_string, "description": "読み取り上の注意点。なければ null"}
        },
        "required": ["orientation", "drawing_type", "fields", "notes"],
        "additionalProperties": False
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


def normalize_value(value: Any) -> str:
    """AIが返した値をテキストに変換する

    Structured Outputs では文字列で返るが、JSONモードに下げた場合は数値・配列・
    オブジェクトで返ることがある。一覧表やExcelで同じように扱えるよう文字列にそろえる。

    Args:
        value: AIが返した値

    Returns:
        str: テキストにした値（値がない場合は空文字）
    """
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return ', '.join(normalize_value(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def collect_raw_fields(raw_results: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """AIの応答からフィールド名ごとの抽出データを取り出す

    現在の形式（fields の配列）と、旧形式（extracted_data の辞書）の両方を受け付ける。

    Args:
        raw_results: AIが返した解析結果

    Returns:
        Dict[str, Dict[str, Any]]: フィールド名 -> 抽出データ（応答の順序を保持）
    """
    collected: Dict[str, Dict[str, Any]] = {}

    fields = raw_results.get('fields')
    if isinstance(fields, list):
        for item in fields:
            if isinstance(item, dict) and str(item.get('name') or '').strip():
                collected[str(item['name']).strip()] = item

    legacy_fields = raw_results.get('extracted_data')
    if isinstance(legacy_fields, dict):
        for name, item in legacy_fields.items():
            # 値だけが返された場合も同じ形式で扱う
            collected.setdefault(str(name), item if isinstance(item, dict) else {'value': item})

    return collected


class DrawingAnalysisAgent:
    """A4図面解析エージェント"""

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
        field_hints: Optional[Dict[str, str]] = None,
        reasoning_effort: Optional[str] = None,
        structured_output: bool = True,
        correction_example_limit: int = 0,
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
            field_hints: フィールド名 -> 抽出のヒント（どこに書かれているか、書式など）
            reasoning_effort: 推論の深さ。None の場合はモデルのデフォルト値を使う
            structured_output: Structured Outputs（JSONスキーマ準拠の応答）を使うか
            correction_example_limit: 過去に人が修正した内容をプロンプトに含める件数（0で無効）
            client: OpenAIクライアント（テスト時などに差し替える）
        """
        self.client = client or openai.OpenAI(api_key=api_key, timeout=timeout_seconds)
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.image_detail = image_detail
        self.max_upload_edge_px = max_upload_edge_px
        self.default_fields = list(default_fields or [])
        self.field_hints = dict(field_hints or {})
        self.reasoning_effort = reasoning_effort
        self.structured_output = structured_output
        self.correction_example_limit = correction_example_limit
        self.db_manager = DatabaseManager(database_path)
        self.image_processor = A4ImageProcessor()
        self.logger = logging.getLogger(__name__)

        # 図面読み取りの共通プロンプト
        self.base_prompt = """
あなたは日本の製造業の技術図面（JIS製図規格、A4サイズ）を読み取る担当者です。
添付した図面画像から、指定されたフィールドの値を抽出してください。

## 読み取りのルール
- 表題欄、部品欄、注記、寸法記入を確認し、図面に書かれている内容だけを答える
- 図面に記載がない、または読み取れないフィールドは value を null、confidence を 0 にする（推測で埋めない）
- source_text には、値の根拠となった図面上の表記をそのまま書き写す（例:「材質 SUS304」）
- value には、そこから取り出した値そのものを書く。寸法は単位を含め、φ・R・±・公差記号は図面の表記どおりに保つ
- confidence は、その値が図面の記載と一致している確からしさ（0〜1）。文字がかすれている、
  候補が複数ある、どの項目の値か判別しにくい場合は低くする
- 指定されたフィールドは、指定された名前のまま、指定された順に返す

## 出力形式
次の構造のJSONオブジェクトのみを返す：
{"orientation": "portrait" または "landscape", "drawing_type": "図面の種類",
 "fields": [{"name": "フィールド名", "value": "値" または null, "source_text": "図面上の表記" または null,
             "confidence": 0〜1, "field_type": "text" | "number" | "dimension" | "date" | "boolean" | "list"}],
 "notes": "読み取り上の注意点" または null}
"""

    def analyze_drawing(
        self,
        image_path: str,
        request: Optional[DrawingAnalysisRequest] = None,
        page: int = 1,
        **options
    ) -> AnalysisResult:
        """A4図面を解析する

        Args:
            image_path: 解析する図面のパス（PNG / JPEG / TIFF / PDF）
            request: 解析リクエストの詳細設定。None の場合は図面から自動作成
            page: 解析するページ番号（1始まり。複数ページのPDF・TIFF用）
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
            self.logger.info(f"図面解析開始: {image_path} (page={page}, model={self.model})")

            # 1. A4図面の前処理
            preprocessing_start = time.time()
            page_count = self.image_processor.get_page_count(image_path)
            if not 1 <= page <= page_count:
                raise ValueError(f"ページ番号が範囲外です: {page}（全{page_count}ページ）")

            drawing_info = self.image_processor.analyze_a4_drawing(image_path, page)
            if not drawing_info.is_valid_a4:
                self.logger.warning(f"A4サイズとして検証できない図面です: {image_path}")
            processing_metrics.image_preprocessing_time = time.time() - preprocessing_start

            # 2. リクエスト情報の処理
            if request is None:
                request = self._create_request(image_path, drawing_info, options)

            # 3. AI解析実行
            ai_start = time.time()
            raw_results = self._request_analysis(
                self._build_prompt(request), image_path, page, processing_metrics
            )
            processing_metrics.ai_analysis_time = time.time() - ai_start

            # 4. 後処理
            post_start = time.time()
            analysis_result = self._post_process_results(
                raw_results, drawing_info, request, page, page_count
            )
            processing_metrics.post_processing_time = time.time() - post_start

            # 5. 処理メトリクス設定
            processing_metrics.processing_time = time.time() - start_time
            analysis_result.processing_metrics = processing_metrics

            # 6. 結果保存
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

    def _build_prompt(self, request: DrawingAnalysisRequest) -> str:
        """解析リクエストから図面読み取りのプロンプトを作成する"""

        target_fields = request.target_fields or self.default_fields
        if target_fields:
            field_lines = []
            for name in target_fields:
                hint = self.field_hints.get(name)
                field_lines.append(f"- {name}: {hint}" if hint else f"- {name}")
            fields_text = (
                "\n".join(field_lines)
                + "\n（上記は必ず fields に含める。図面にこれ以外の重要な記載事項があれば追加してよい）"
            )
        else:
            fields_text = "図面に記載されている主要な項目すべて（識別情報、材質、寸法、仕様、管理情報）"

        prompt = f"{self.base_prompt}\n## 抽出するフィールド\n{fields_text}\n"
        prompt += self._build_correction_examples(target_fields)
        if request.product_type:
            prompt += f"\n## 補足\n製品タイプ: {request.product_type.value}\n"
        return prompt

    def _build_correction_examples(self, target_fields: List[str]) -> str:
        """過去に人が修正した内容を、プロンプトに含める修正例の文章にする

        Args:
            target_fields: 抽出対象のフィールド名（空の場合は全フィールドの修正例を使う）

        Returns:
            str: 修正例のセクション。修正例がない、または無効の場合は空文字
        """
        if self.correction_example_limit <= 0:
            return ""

        try:
            corrections = self.db_manager.get_recent_corrections(
                self.correction_example_limit, target_fields or None
            )
        except Exception as e:
            # 修正例は補助情報なので、取得できなくても解析は続ける
            self.logger.warning(f"修正例を取得できませんでした: {e}")
            return ""

        if not corrections:
            return ""

        lines = []
        for correction in corrections:
            original = (
                f"「{correction['original_value']}」と読み取った"
                if correction['original_value'] else "読み取れなかった"
            )
            corrected = (
                f"正しくは「{correction['corrected_value']}」"
                if correction['corrected_value'] else "正しくは記載なし"
            )
            source = f"（図面上の表記: {correction['source_text']}）" if correction['source_text'] else ""
            lines.append(f"- {correction['field_name']}: {original} → {corrected}{source}")

        return (
            "\n## 過去の修正例\n"
            "以前の別の図面の読み取りで、人が次のように修正しました。同じ種類の読み間違いを避けるための"
            "参考です。今回の図面の値は、必ず今回の図面の記載から読み取ってください"
            "（修正例の値をそのまま使わない）。\n"
            + "\n".join(lines) + "\n"
        )

    def _request_analysis(
        self,
        prompt: str,
        image_path: str,
        page: int,
        processing_metrics: ProcessingMetrics
    ) -> Dict[str, Any]:
        """図面画像とプロンプトをAIに送信し、JSON形式の解析結果を取得する

        Args:
            prompt: 解析プロンプト
            image_path: 図面ファイルのパス
            page: 送信するページ番号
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
                                "url": self._encode_image(image_path, page),
                                "detail": self.image_detail
                            }
                        }
                    ]
                }
            ],
            'max_completion_tokens': self.max_output_tokens,
            'response_format': self._response_format()
        }
        # 任意パラメータは明示的に設定された場合のみ送信する
        if self.temperature is not None:
            request_params['temperature'] = self.temperature
        if self.reasoning_effort:
            request_params['reasoning_effort'] = self.reasoning_effort

        response = self._create_completion(request_params)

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

    def _response_format(self) -> Dict[str, Any]:
        """APIに指定する応答形式を返す"""

        if not self.structured_output:
            return dict(JSON_OBJECT_FORMAT)
        return {
            "type": "json_schema",
            "json_schema": {
                "name": RESPONSE_SCHEMA_NAME,
                "strict": True,
                "schema": build_response_schema()
            }
        }

    def _create_completion(self, request_params: Dict[str, Any]) -> Any:
        """Chat Completions APIを呼び出す

        モデルが対応していないパラメータで拒否された場合は、そのパラメータを外して
        （応答形式はJSONモードに下げて）再実行する。旧設定ファイルの引き継ぎや、
        モデルを切り替えた直後でも解析を止めないための処理。
        """

        while True:
            try:
                return self.client.chat.completions.create(**request_params)
            except openai.BadRequestError as e:
                rejected_param = str(getattr(e, 'param', None) or '').split('.')[0]

                if rejected_param in DROPPABLE_REQUEST_PARAMS and rejected_param in request_params:
                    self.logger.warning(
                        f"モデル {self.model} は {rejected_param} の指定に対応していないため、"
                        f"指定を外して再実行します（config.yaml の openai.{rejected_param} を削除してください）"
                    )
                    del request_params[rejected_param]
                elif (
                    rejected_param == 'response_format'
                    and request_params['response_format'] != JSON_OBJECT_FORMAT
                ):
                    self.logger.warning(
                        f"モデル {self.model} は Structured Outputs に対応していないため、"
                        "JSONモードで再実行します（config.yaml の openai.structured_output を false にしてください）"
                    )
                    request_params['response_format'] = dict(JSON_OBJECT_FORMAT)
                else:
                    raise

    def _post_process_results(
        self,
        raw_results: Dict[str, Any],
        drawing_info: A4DrawingInfo,
        request: DrawingAnalysisRequest,
        page: int,
        page_count: int
    ) -> AnalysisResult:
        """AIの応答を解析結果オブジェクトに変換する"""

        extracted_data: Dict[str, ExtractionResult] = {}

        for field_name, field_data in collect_raw_fields(raw_results).items():
            value = normalize_value(field_data.get('value'))
            position = field_data.get('position')
            source_text = field_data.get('source_text', field_data.get('raw_value'))

            extracted_data[field_name] = ExtractionResult(
                field_name=field_name,
                value=value,
                # 値が読み取れなかったフィールドは、AIが信頼度を付けていても0として扱う
                confidence=normalize_confidence(field_data.get('confidence')) if value else 0.0,
                position=position if isinstance(position, dict) else None,
                extraction_method=normalize_extraction_method(field_data.get('extraction_method')),
                field_type=normalize_field_type(field_data.get('field_type')),
                raw_value=None if source_text is None else str(source_text)
            )

        # 指定されたフィールドは、応答から漏れていても結果に含める
        for field_name in request.target_fields or self.default_fields:
            extracted_data.setdefault(
                field_name,
                ExtractionResult(field_name=field_name, value='', confidence=0.0)
            )

        # A4情報の追加
        a4_info = {
            'orientation': drawing_info.orientation,
            'is_valid_a4': drawing_info.is_valid_a4,
            'dpi': drawing_info.dpi,
            'scale_factor': drawing_info.scale_factor,
            'width': drawing_info.width,
            'height': drawing_info.height,
            'page': page,
            'page_count': page_count
        }

        return AnalysisResult(
            drawing_path=request.drawing_info.file_path,
            extracted_data=extracted_data,
            product_type=request.product_type.value if request.product_type else None,
            a4_info=a4_info,
            metadata={
                'model': self.model,
                'drawing_type': raw_results.get('drawing_type'),
                'notes': raw_results.get('notes'),
                'request_options': request.to_dict(),
                'raw_results': raw_results
            }
        )

    def _save_analysis_result(self, analysis_result: AnalysisResult) -> None:
        """解析結果をデータベースに保存"""

        try:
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

        except Exception as e:
            self.logger.error(f"解析結果保存エラー: {e}")

    def _encode_image(self, image_path: str, page: int = 1) -> str:
        """図面をAIへ送信できるdata URL（base64）に変換する"""

        image_bytes, mime_type = self.image_processor.prepare_image_for_upload(
            image_path, self.max_upload_edge_px, page
        )
        encoded = base64.b64encode(image_bytes).decode('utf-8')
        return f"data:{mime_type};base64,{encoded}"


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
        default_fields=config.get_extraction_fields(),
        field_hints=config.get_field_hints(),
        reasoning_effort=openai_config['reasoning_effort'],
        structured_output=openai_config['structured_output'],
        correction_example_limit=config.get_correction_example_limit()
    )
