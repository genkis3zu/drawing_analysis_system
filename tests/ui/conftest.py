"""画面テストの共通フィクスチャ

外部との境界である openai.OpenAI だけを代役に差し替え、アップロードから解析・
データベース保存・画面表示までは実際のコードを動かす。
"""

from typing import Callable, Optional

import openai
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from src.utils.config import API_KEY_ENV_VAR, CONFIG_PATH_ENV_VAR, SystemConfig
from src.utils.database import DatabaseManager
from tests.ui.helpers import (
    DEFAULT_FIELDS, HIGH_CONFIDENCE, TEST_API_KEY, TEST_MODEL, DrawingFields, FakeOpenAI, drawing_bytes
)

# 1回の画面描画を待つ上限（秒）。解析やExcel作成を含むため余裕を持たせる
RUN_TIMEOUT_SECONDS = 60


@pytest.fixture
def fake_openai(monkeypatch) -> FakeOpenAI:
    """OpenAIクライアントを代役に差し替える"""
    fake = FakeOpenAI()
    monkeypatch.setattr(openai, "OpenAI", fake.connect)
    return fake


@pytest.fixture
def config(tmp_path, monkeypatch) -> SystemConfig:
    """保存先をすべてテスト用ディレクトリに向けた設定（APIキー設定済み・リトライなし）"""
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.dump({
        "openai": {"api_key": TEST_API_KEY, "model": TEST_MODEL},
        "database": {
            "path": str(tmp_path / "db" / "test.db"),
            "backup_path": str(tmp_path / "backups")
        },
        "files": {
            "input_directory": str(tmp_path / "input"),
            "output_directory": str(tmp_path / "output"),
            "upload_directory": str(tmp_path / "uploads")
        },
        "processing": {"retry_attempts": 0},
        "extraction": {"default_fields": list(DEFAULT_FIELDS)},
        "logging": {"file": str(tmp_path / "logs" / "test.log")}
    }, allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv(CONFIG_PATH_ENV_VAR, str(config_path))
    monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
    return SystemConfig()


@pytest.fixture
def database(config) -> DatabaseManager:
    """画面と同じデータベースへの接続（履歴の準備と、保存された内容の確認用）"""
    return DatabaseManager(config.get_database_config()["path"])


def _render_page(page_name: str) -> None:
    """1ページだけを表示するスクリプト（AppTest がこの関数の中身を単独で実行する）"""
    import importlib
    importlib.import_module(f"src.ui.views.{page_name}").show()


@pytest.fixture
def open_page(config, fake_openai) -> Callable[..., AppTest]:
    """ページ名を指定して画面を開くファクトリ"""
    def open_named_page(page_name: str, page_config: Optional[SystemConfig] = config) -> AppTest:
        app = AppTest.from_function(
            _render_page, args=(page_name,), default_timeout=RUN_TIMEOUT_SECONDS
        )
        app.session_state["config"] = page_config
        app.run()
        assert not app.exception
        return app
    return open_named_page


@pytest.fixture
def save_result(tmp_path, database) -> Callable[..., int]:
    """解析済みの図面を履歴に追加し、解析結果IDを返すファクトリ"""
    def save(
        name: str,
        fields: Optional[DrawingFields] = None,
        folder: str = "drawings",
        with_file: bool = True
    ) -> int:
        path = tmp_path / folder / name
        if with_file:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(drawing_bytes())
        return database.save_analysis_result({
            "drawing_path": str(path),
            "template_id": None,
            "product_type": None,
            "extracted_data": {
                field_name: {"field_name": field_name, "value": value, "confidence": confidence}
                for field_name, (value, confidence) in (fields or DEFAULT_FIELDS).items()
            },
            "confidence_score": HIGH_CONFIDENCE,
            "processing_time": 1.0,
            "a4_info": {"is_valid_a4": True, "page": 1, "page_count": 1}
        })
    return save
