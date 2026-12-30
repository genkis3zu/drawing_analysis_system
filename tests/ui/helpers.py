"""画面テストの補助（OpenAIの代役・図面データの作成・画面の操作と読み取り）"""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image
from streamlit.testing.v1 import AppTest

from src.models.analysis_result import AnalysisResult
from src.utils.config import SystemConfig
from src.utils.database import DatabaseManager

TEST_API_KEY = "sk-test-key-1234"
TEST_MODEL = "test-vision-model"
TEST_TOTAL_TOKENS = 100

TEST_DPI = 150
A4_SIZE_PX = (1240, 1754)  # 210x297mm at 150DPI

HIGH_CONFIDENCE = 0.95
LOW_CONFIDENCE = 0.4

# フィールド名 -> (値, 信頼度)
DrawingFields = Dict[str, Tuple[Optional[str], float]]

PART_NUMBER = "部品番号"
MATERIAL = "材質"
DEFAULT_FIELDS: DrawingFields = {
    PART_NUMBER: ("A-123", HIGH_CONFIDENCE),
    MATERIAL: ("SUS304", LOW_CONFIDENCE),
}
# DEFAULT_FIELDS の表での行番号
PART_NUMBER_ROW = 0
MATERIAL_ROW = 1


class FakeOpenAI:
    """OpenAIクライアントの代役。設定した内容で応答し、受け取った内容を記録する"""

    def __init__(self) -> None:
        self.fields: DrawingFields = dict(DEFAULT_FIELDS)
        self.error: Optional[Exception] = None
        self.requests: List[Dict[str, Any]] = []
        self.checked_models: List[str] = []
        self.api_keys: List[Optional[str]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(retrieve=self._retrieve)

    def connect(self, api_key: Optional[str] = None, **_: Any) -> "FakeOpenAI":
        """openai.OpenAI(...) の代わりに呼ばれる"""
        self.api_keys.append(api_key)
        return self

    def _create(self, **request: Any) -> SimpleNamespace:
        self.requests.append(request)
        if self.error:
            raise self.error
        content = json.dumps({
            "orientation": "portrait",
            "drawing_type": "機械部品",
            "fields": [
                {"name": name, "value": value, "source_text": value,
                 "confidence": confidence, "field_type": "text"}
                for name, (value, confidence) in self.fields.items()
            ],
            "notes": None
        })
        return SimpleNamespace(
            choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=content, refusal=None)
            )],
            usage=SimpleNamespace(total_tokens=TEST_TOTAL_TOKENS)
        )

    def _retrieve(self, model: str) -> SimpleNamespace:
        self.checked_models.append(model)
        if self.error:
            raise self.error
        return SimpleNamespace(id=model)


def drawing_bytes(image_format: str = "PNG", pages: int = 1) -> bytes:
    """A4縦向きの図面画像を作成する（pages に2以上を指定できるのはTIFFのみ）"""
    images = [Image.new("RGB", A4_SIZE_PX, "white") for _ in range(pages)]
    options = {"save_all": True, "append_images": images[1:]} if pages > 1 else {}
    buffer = io.BytesIO()
    images[0].save(buffer, format=image_format, dpi=(TEST_DPI, TEST_DPI), **options)
    return buffer.getvalue()


def saved_results(database: DatabaseManager) -> List[AnalysisResult]:
    """データベースに保存されている解析結果を新しい順に返す"""
    return [AnalysisResult.from_record(record) for record in database.get_analysis_results()]


def saved_config() -> SystemConfig:
    """設定ファイルを読み直す（画面での変更がファイルに保存されたことの確認用）"""
    return SystemConfig()


def create_input_directory(config: SystemConfig) -> Path:
    """フォルダ一括処理の入力ディレクトリを作成して返す"""
    path = Path(config.get("files.input_directory"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_by_label(elements: Any, label: str) -> Any:
    """ラベルに指定の文字を含む唯一の要素を返す"""
    matches = [element for element in elements if label in element.label]
    labels = [element.label for element in elements]
    assert len(matches) == 1, f"「{label}」に一致する要素が{len(matches)}件です: {labels}"
    return matches[0]


def click(app: AppTest, label: str) -> AppTest:
    """ラベルに指定の文字を含むボタンを押して再描画する

    AppTest は無効なボタンも押せてしまうため、押せる状態であることも確認する。
    """
    button = find_by_label(app.button, label)
    assert not button.disabled, f"ボタン「{button.label}」は無効です"
    return button.click().run()


def edit_table(
    app: AppTest,
    key: str,
    edited: Optional[Dict[int, Dict[str, Any]]] = None,
    added: Optional[List[Dict[str, Any]]] = None,
    deleted: Optional[List[int]] = None
) -> AppTest:
    """編集できる表（data_editor）のセルの変更・行の追加・行の削除を行って再描画する"""
    app.session_state[key] = {
        "edited_rows": edited or {}, "added_rows": added or [], "deleted_rows": deleted or []
    }
    return app.run()


def messages(elements: Any) -> str:
    """成功・警告・エラーなどの表示を1つの文字列にまとめる"""
    return "\n".join(str(element.value) for element in elements)


def metric_values(app: AppTest) -> Dict[str, str]:
    """画面の数値表示を ラベル -> 値 の辞書で返す"""
    return {metric.label: metric.value for metric in app.metric}


def table_with_column(app: AppTest, column: str) -> List[Dict[str, Any]]:
    """指定した列を持つ唯一の表の内容を、行の辞書のリストで返す"""
    tables = [table.value for table in app.dataframe if column in table.value.columns]
    assert len(tables) == 1, f"列「{column}」を持つ表が{len(tables)}件です"
    return tables[0].to_dict("records")
