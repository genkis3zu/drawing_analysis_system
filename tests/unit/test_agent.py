"""DrawingAnalysisAgentのユニットテスト"""

import base64
import io
import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import openai
import pytest
from PIL import Image

try:
    import httpx2 as http_client  # openai SDK 3.x 以降
except ImportError:
    import httpx as http_client  # それ以前のSDK

from src.core.agent import (
    JSON_OBJECT_FORMAT,
    DrawingAnalysisAgent,
    DrawingAnalysisError,
    build_response_schema,
    create_agent_from_config,
    normalize_confidence,
    normalize_extraction_method,
    normalize_field_type,
    normalize_value,
    parse_json_response,
)
from src.models.analysis_result import ExtractionMethod, FieldType
from src.utils.config import API_KEY_ENV_VAR, SystemConfig

TEST_MODEL = "test-vision-model"
TEST_MAX_OUTPUT_TOKENS = 1234
TEST_TOTAL_TOKENS = 4321
TEST_DPI = 300
A4_SIZE_PX = (2480, 3508)  # 210x297mm at 300DPI


def make_response(
    content: Optional[str],
    finish_reason: str = "stop",
    refusal: Optional[str] = None
) -> SimpleNamespace:
    """Chat Completions APIのレスポンスを模したオブジェクトを作成"""
    return SimpleNamespace(
        choices=[SimpleNamespace(
            finish_reason=finish_reason,
            message=SimpleNamespace(content=content, refusal=refusal)
        )],
        usage=SimpleNamespace(total_tokens=TEST_TOTAL_TOKENS)
    )


def make_bad_request_error(param: str) -> openai.BadRequestError:
    """指定パラメータが原因の400エラーを作成"""
    request = http_client.Request("POST", "https://api.openai.com/v1/chat/completions")
    return openai.BadRequestError(
        f"Unsupported value: '{param}'",
        response=http_client.Response(400, request=request),
        body={"param": param, "code": "unsupported_value", "type": "invalid_request_error"}
    )


class FakeCompletions:
    """chat.completions の代役。呼び出し引数を記録し、用意した応答を順に返す"""

    def __init__(self, outcomes: List[Any]):
        self.outcomes = list(outcomes)
        self.calls: List[Dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class TestDrawingAnalysisAgent:
    """DrawingAnalysisAgentのテストクラス"""

    @pytest.fixture
    def analysis_payload(self) -> Dict[str, Any]:
        """AIが返す解析結果"""
        return {
            "orientation": "portrait",
            "drawing_type": "機械部品",
            "fields": [
                {"name": "部品番号", "value": "A-123", "source_text": "部品番号 A-123",
                 "confidence": 0.95, "field_type": "text"},
                {"name": "材質", "value": "SUS304", "source_text": "材質 SUS304",
                 "confidence": 0.88, "field_type": "text"}
            ],
            "notes": None
        }

    @pytest.fixture
    def drawing_path(self, tmp_path) -> str:
        """A4縦向きのテスト図面"""
        path = tmp_path / "drawing.png"
        Image.new("RGB", A4_SIZE_PX, "white").save(path, dpi=(TEST_DPI, TEST_DPI))
        return str(path)

    @pytest.fixture
    def make_agent(self, tmp_path):
        """応答を指定してエージェントと代役クライアントを作成するファクトリ"""
        def factory(outcomes: List[Any], **agent_options: Any):
            completions = FakeCompletions(outcomes)
            client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
            agent = DrawingAnalysisAgent(
                api_key=None,
                database_path=str(tmp_path / "test.db"),
                model=TEST_MODEL,
                max_output_tokens=TEST_MAX_OUTPUT_TOKENS,
                client=client,
                **agent_options
            )
            return agent, completions
        return factory

    def test_図面解析_抽出データを返す(self, make_agent, drawing_path, analysis_payload):
        """AIの応答から抽出データと処理メトリクスが得られることをテスト"""
        # Given
        agent, _ = make_agent([make_response(json.dumps(analysis_payload, ensure_ascii=False))])

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        assert list(result.extracted_data) == ["部品番号", "材質"]
        assert result.extracted_data["部品番号"].value == "A-123"
        assert result.extracted_data["部品番号"].raw_value == "部品番号 A-123"
        assert result.extracted_data["材質"].confidence == pytest.approx(0.88)
        assert result.a4_info["is_valid_a4"] is True
        assert result.processing_metrics.api_calls == 1
        assert result.processing_metrics.tokens_used == TEST_TOTAL_TOKENS
        assert result.metadata["model"] == TEST_MODEL

    def test_図面解析_設定したモデルとパラメータで送信(self, make_agent, drawing_path, analysis_payload):
        """設定値がAPIリクエストに反映されることをテスト"""
        # Given
        image_detail = "original"
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], image_detail=image_detail
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        request = completions.calls[0]
        assert request["model"] == TEST_MODEL
        assert request["max_completion_tokens"] == TEST_MAX_OUTPUT_TOKENS
        assert request["response_format"]["type"] == "json_schema"
        assert request["response_format"]["json_schema"]["strict"] is True
        assert request["response_format"]["json_schema"]["schema"] == build_response_schema()
        # 廃止されたパラメータと、未設定の任意パラメータは送信しない
        assert "max_tokens" not in request
        assert "temperature" not in request
        assert "reasoning_effort" not in request
        image_part = request["messages"][0]["content"][1]
        assert image_part["image_url"]["detail"] == image_detail

    def test_図面解析_画像をPNGのdataURLで送信(self, make_agent, tmp_path, analysis_payload):
        """JPEG図面でも正しいMIMEタイプのdata URLで送信されることをテスト"""
        # Given: 拡張子 .jpg の図面
        jpg_path = tmp_path / "drawing.jpg"
        Image.new("RGB", A4_SIZE_PX, "white").save(jpg_path, dpi=(TEST_DPI, TEST_DPI))
        agent, completions = make_agent([make_response(json.dumps(analysis_payload))])

        # When
        agent.analyze_drawing(str(jpg_path))

        # Then
        url = completions.calls[0]["messages"][0]["content"][1]["image_url"]["url"]
        prefix = "data:image/png;base64,"
        assert url.startswith(prefix)
        sent_image = Image.open(io.BytesIO(base64.b64decode(url[len(prefix):])))
        assert sent_image.size == A4_SIZE_PX

    def test_図面解析_既定フィールドをプロンプトに含める(self, make_agent, drawing_path, analysis_payload):
        """対象フィールド未指定時は既定フィールドを抽出対象にすることをテスト"""
        # Given
        default_fields = ["部品番号", "表面処理"]
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], default_fields=default_fields
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        prompt = completions.calls[0]["messages"][0]["content"][0]["text"]
        for field_name in default_fields:
            assert f"- {field_name}" in prompt

    def test_図面解析_フィールドのヒントをプロンプトに含める(self, make_agent, drawing_path, analysis_payload):
        """フィールドごとのヒントがAIに伝わることをテスト"""
        # Given
        hint = "表題欄の右下に記載"
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))],
            default_fields=["部品番号"], field_hints={"部品番号": hint}
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        prompt = completions.calls[0]["messages"][0]["content"][0]["text"]
        assert f"- 部品番号: {hint}" in prompt

    def test_図面解析_過去の修正例をプロンプトに含める(self, make_agent, drawing_path, analysis_payload):
        """人が修正した内容が、次の解析のプロンプトに修正例として含まれることをテスト"""
        # Given: 1回目の解析結果の材質を人が修正して保存
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))],
            default_fields=["部品番号", "材質"], correction_example_limit=5
        )
        first = agent.analyze_drawing(drawing_path)
        first.apply_edits({"材質": "SUS316L"})
        agent.db_manager.update_analysis_result(
            int(first.result_id),
            {name: field.to_dict() for name, field in first.extracted_data.items()},
            first.confidence_score
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then: 1回目のプロンプトには修正例がなく、2回目には含まれる
        first_prompt, second_prompt = (
            call["messages"][0]["content"][0]["text"] for call in completions.calls
        )
        assert "過去の修正例" not in first_prompt
        assert "- 材質: 「SUS304」と読み取った → 正しくは「SUS316L」" in second_prompt

    def test_図面解析_修正例は無効にできる(self, make_agent, drawing_path, analysis_payload):
        """件数を0にすると、修正があってもプロンプトに含めないことをテスト"""
        # Given
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], correction_example_limit=0
        )
        first = agent.analyze_drawing(drawing_path)
        first.apply_edits({"材質": "SUS316L"})
        agent.db_manager.update_analysis_result(
            int(first.result_id),
            {name: field.to_dict() for name, field in first.extracted_data.items()},
            first.confidence_score
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        assert "過去の修正例" not in completions.calls[-1]["messages"][0]["content"][0]["text"]

    def test_図面解析_応答にない指定フィールドも結果に含める(self, make_agent, drawing_path, analysis_payload):
        """AIが返さなかった指定フィールドは空値・信頼度0で結果に含めることをテスト"""
        # Given
        missing_field = "表面処理"
        agent, _ = make_agent(
            [make_response(json.dumps(analysis_payload))], default_fields=["部品番号", missing_field]
        )

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        assert result.extracted_data[missing_field].value == ""
        assert result.extracted_data[missing_field].confidence == 0.0

    def test_図面解析_推論の深さが設定されていれば送信(self, make_agent, drawing_path, analysis_payload):
        """推論の深さを設定した場合は送信されることをテスト"""
        # Given
        reasoning_effort = "low"
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], reasoning_effort=reasoning_effort
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        assert completions.calls[0]["reasoning_effort"] == reasoning_effort

    def test_図面解析_StructuredOutputs無効時はJSONモード(self, make_agent, drawing_path, analysis_payload):
        """Structured Outputs を無効にした場合はJSONモードで送信することをテスト"""
        # Given
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], structured_output=False
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        assert completions.calls[0]["response_format"] == JSON_OBJECT_FORMAT

    def test_図面解析_StructuredOutputs非対応モデルはJSONモードで再実行(
        self, make_agent, drawing_path, analysis_payload
    ):
        """応答形式が拒否された場合、JSONモードに下げて再実行することをテスト"""
        # Given: 1回目は応答形式が原因の400エラー、2回目は成功
        agent, completions = make_agent(
            [make_bad_request_error("response_format"), make_response(json.dumps(analysis_payload))]
        )

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        assert len(completions.calls) == 2
        assert completions.calls[1]["response_format"] == JSON_OBJECT_FORMAT
        assert "部品番号" in result.extracted_data

    def test_図面解析_複数ページPDFの指定ページを解析(self, make_agent, tmp_path, analysis_payload):
        """複数ページのPDFで、指定したページの画像が送信されることをテスト"""
        # Given: 1ページ目が白、2ページ目が黒のPDF
        pdf_path = tmp_path / "drawings.pdf"
        pages = [Image.new("RGB", A4_SIZE_PX, color) for color in ("white", "black")]
        pages[0].save(pdf_path, save_all=True, append_images=pages[1:], resolution=TEST_DPI)
        agent, completions = make_agent([make_response(json.dumps(analysis_payload))])

        # When
        result = agent.analyze_drawing(str(pdf_path), page=2)

        # Then
        url = completions.calls[0]["messages"][0]["content"][1]["image_url"]["url"]
        sent_image = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
        assert sent_image.convert("L").getpixel((0, 0)) == 0
        assert result.page == 2
        assert result.drawing_name == "drawings.pdf (p.2)"

    def test_図面解析_範囲外のページはエラー(self, make_agent, drawing_path, analysis_payload):
        """存在しないページを指定した場合は解析エラーになり、APIを呼ばないことをテスト"""
        # Given
        agent, completions = make_agent([make_response(json.dumps(analysis_payload))])

        # When/Then
        with pytest.raises(DrawingAnalysisError, match="ページ番号"):
            agent.analyze_drawing(drawing_path, page=2)
        assert completions.calls == []

    def test_図面解析_温度が設定されていれば送信(self, make_agent, drawing_path, analysis_payload):
        """温度を明示的に設定した場合は送信されることをテスト"""
        # Given
        temperature = 0.2
        agent, completions = make_agent(
            [make_response(json.dumps(analysis_payload))], temperature=temperature
        )

        # When
        agent.analyze_drawing(drawing_path)

        # Then
        assert completions.calls[0]["temperature"] == temperature

    def test_図面解析_温度非対応モデルは温度なしで再実行(self, make_agent, drawing_path, analysis_payload):
        """温度指定が拒否された場合、温度を外して再実行することをテスト"""
        # Given: 1回目は温度が原因の400エラー、2回目は成功
        agent, completions = make_agent(
            [make_bad_request_error("temperature"), make_response(json.dumps(analysis_payload))],
            temperature=0.1
        )

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        assert len(completions.calls) == 2
        assert "temperature" not in completions.calls[1]
        assert "部品番号" in result.extracted_data

    def test_図面解析_表記ゆれと欠損値を正規化(self, make_agent, drawing_path):
        """旧形式（extracted_data の辞書）や表記ゆれ・欠損があっても結果に変換できることをテスト"""
        # Given
        payload = {
            "extracted_data": {
                "部品番号": {"value": "A-123", "confidence": "0.9", "extraction_method": "OCR",
                             "field_type": "unknown_type"},
                "重量": {"value": None, "confidence": 0.4},
                "寸法": "100x50"
            }
        }
        agent, _ = make_agent([make_response(json.dumps(payload, ensure_ascii=False))])

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        part_number = result.extracted_data["部品番号"]
        assert part_number.confidence == pytest.approx(0.9)
        assert part_number.extraction_method == ExtractionMethod.OCR
        assert part_number.field_type == FieldType.TEXT
        # 読み取れなかったフィールドは空値・信頼度0として残す
        assert result.extracted_data["重量"].value == ""
        assert result.extracted_data["重量"].confidence == 0.0
        # 値だけが返されたフィールドも取り込む
        assert result.extracted_data["寸法"].value == "100x50"

    def test_図面解析_コードフェンス付きJSONを解釈(self, make_agent, drawing_path, analysis_payload):
        """コードフェンスで囲まれたJSON応答を解釈できることをテスト"""
        # Given
        fenced = "```json\n" + json.dumps(analysis_payload, ensure_ascii=False) + "\n```"
        agent, _ = make_agent([make_response(fenced)])

        # When
        result = agent.analyze_drawing(drawing_path)

        # Then
        assert set(result.extracted_data) == {"部品番号", "材質"}

    def test_図面解析_結果を履歴に保存(self, make_agent, drawing_path, analysis_payload):
        """解析結果がデータベースに保存され履歴から取得できることをテスト"""
        # Given
        agent, _ = make_agent([make_response(json.dumps(analysis_payload))])

        # When
        agent.analyze_drawing(drawing_path)
        history = agent.db_manager.get_analysis_results()

        # Then
        assert len(history) == 1
        assert history[0]["drawing_path"] == drawing_path

    def test_図面解析_ファイルが存在しない(self, make_agent, tmp_path):
        """存在しないファイルは FileNotFoundError になり、APIを呼ばないことをテスト"""
        # Given
        agent, completions = make_agent([make_response("{}")])

        # When/Then
        with pytest.raises(FileNotFoundError):
            agent.analyze_drawing(str(tmp_path / "missing.png"))
        assert completions.calls == []

    def test_図面解析_画像として読めないファイル(self, make_agent, tmp_path):
        """画像として読み込めないファイルは解析エラーになることをテスト"""
        # Given
        broken_path = tmp_path / "broken.png"
        broken_path.write_text("画像ではありません", encoding="utf-8")
        agent, completions = make_agent([make_response("{}")])

        # When/Then
        with pytest.raises(DrawingAnalysisError):
            agent.analyze_drawing(str(broken_path))
        assert completions.calls == []

    def test_図面解析_応答が途中で打ち切られた(self, make_agent, drawing_path):
        """出力トークン上限で打ち切られた応答は解析エラーになることをテスト"""
        # Given
        agent, _ = make_agent([make_response('{"extracted_data": {', finish_reason="length")])

        # When/Then
        with pytest.raises(DrawingAnalysisError, match="max_tokens"):
            agent.analyze_drawing(drawing_path)

    def test_図面解析_応答が空(self, make_agent, drawing_path):
        """応答が空（拒否を含む）の場合は解析エラーになることをテスト"""
        # Given
        refusal_message = "対応できません"
        agent, _ = make_agent([make_response(None, refusal=refusal_message)])

        # When/Then
        with pytest.raises(DrawingAnalysisError, match=refusal_message):
            agent.analyze_drawing(drawing_path)

    def test_図面解析_APIエラーは解析エラーとして送出(self, make_agent, drawing_path):
        """OpenAI APIのエラーは握りつぶさず解析エラーとして送出することをテスト"""
        # Given: 温度以外が原因の400エラー
        agent, completions = make_agent([make_bad_request_error("model")])

        # When/Then
        with pytest.raises(DrawingAnalysisError, match="OpenAI API"):
            agent.analyze_drawing(drawing_path)
        assert len(completions.calls) == 1


class TestResponseNormalization:
    """AI応答の解釈・正規化関数のテストクラス"""

    @pytest.mark.parametrize("value, expected", [
        ("  SUS304 ", "SUS304"),
        (None, ""),
        (12.5, "12.5"),
        (["100", 50], "100, 50"),
        ({"幅": 100}, '{"幅": 100}'),
    ])
    def test_値の正規化(self, value, expected):
        """文字列以外で返された値も、テキストにそろえることをテスト"""
        assert normalize_value(value) == expected

    def test_JSON解釈_前後に説明文がある(self):
        """JSONの前後に文章があっても解釈できることをテスト"""
        assert parse_json_response('結果です: {"a": 1} 以上') == {"a": 1}

    @pytest.mark.parametrize("content", ["", "JSONではない文章", '{"a": ', "[1, 2]"])
    def test_JSON解釈_解釈できない応答(self, content):
        """JSONオブジェクトとして解釈できない応答はエラーになることをテスト"""
        with pytest.raises(DrawingAnalysisError):
            parse_json_response(content)

    @pytest.mark.parametrize("value, expected", [
        ("OCR", ExtractionMethod.OCR),
        ("AI", ExtractionMethod.AI_VISION),
        ("Pattern", ExtractionMethod.PATTERN_MATCH),
        ("pattern_match", ExtractionMethod.PATTERN_MATCH),
        ("想定外の値", ExtractionMethod.AI_VISION),
        (None, ExtractionMethod.AI_VISION),
    ])
    def test_抽出方法の正規化(self, value, expected):
        """抽出方法の表記ゆれを吸収できることをテスト"""
        assert normalize_extraction_method(value) == expected

    @pytest.mark.parametrize("value, expected", [
        ("dimension", FieldType.DIMENSION),
        ("Number", FieldType.NUMBER),
        ("想定外の値", FieldType.TEXT),
        (None, FieldType.TEXT),
    ])
    def test_フィールドタイプの正規化(self, value, expected):
        """フィールドタイプの不明な値は text として扱うことをテスト"""
        assert normalize_field_type(value) == expected

    @pytest.mark.parametrize("value, expected", [
        (0.5, 0.5), ("0.75", 0.75), (1.8, 1.0), (-0.2, 0.0), ("高い", 0.0), (None, 0.0),
    ])
    def test_信頼度の正規化(self, value, expected):
        """信頼度を 0.0〜1.0 の数値に変換できることをテスト"""
        assert normalize_confidence(value) == pytest.approx(expected)


class TestCreateAgentFromConfig:
    """設定からのエージェント作成のテストクラス"""

    @pytest.fixture
    def write_config(self, tmp_path, monkeypatch):
        """設定ファイルを作成して SystemConfig を返すファクトリ"""
        monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)

        def factory(openai_section: str) -> SystemConfig:
            config_path = tmp_path / "config.yaml"
            config_path.write_text(
                f"openai:\n{openai_section}\n"
                f"database:\n  path: \"{tmp_path / 'test.db'}\"\n",
                encoding="utf-8"
            )
            return SystemConfig(str(config_path))
        return factory

    def test_設定値がエージェントに反映される(self, write_config):
        """モデル名などの設定値がエージェントに渡されることをテスト"""
        # Given
        model = "configured-model"
        max_tokens = 3210
        config = write_config(
            f'  api_key: "test-api-key"\n  model: "{model}"\n  max_tokens: {max_tokens}'
        )

        # When
        agent = create_agent_from_config(config)

        # Then
        assert agent.model == model
        assert agent.max_output_tokens == max_tokens
        assert agent.temperature is None
        assert agent.default_fields == config.get("extraction.default_fields")

    def test_APIキー未設定はエラー(self, write_config):
        """APIキーが未設定の場合はエージェントを作成できないことをテスト"""
        # Given
        config = write_config('  model: "configured-model"')

        # When/Then
        with pytest.raises(ValueError, match="APIキー"):
            create_agent_from_config(config)


class TestResponseSchema:
    """Structured Outputs 用スキーマのテストクラス"""

    @staticmethod
    def _collect_objects(schema):
        """スキーマ内のすべてのオブジェクト定義を再帰的に集める"""
        objects = []
        if isinstance(schema, dict):
            if schema.get("type") == "object":
                objects.append(schema)
            for value in schema.values():
                objects.extend(TestResponseSchema._collect_objects(value))
        return objects

    def test_strictモードの制約を満たす(self):
        """全オブジェクトが「全プロパティ必須・追加プロパティ禁止」であることをテスト"""
        objects = self._collect_objects(build_response_schema())

        assert objects
        for definition in objects:
            assert definition["additionalProperties"] is False
            assert set(definition["required"]) == set(definition["properties"])

    def test_フィールドタイプは定義済みの値のみ(self):
        """field_type の候補が FieldType と一致することをテスト"""
        field_schema = build_response_schema()["properties"]["fields"]["items"]

        assert set(field_schema["properties"]["field_type"]["enum"]) == {t.value for t in FieldType}
