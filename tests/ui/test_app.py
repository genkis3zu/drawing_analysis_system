"""エントリーポイント（streamlit_app.py）と全ページ共通の表示のテスト"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.utils.config import API_KEY_PLACEHOLDER
from tests.ui.conftest import RUN_TIMEOUT_SECONDS
from tests.ui.helpers import TEST_MODEL, messages

APP_PATH = Path(__file__).parent.parent.parent / "src" / "ui" / "streamlit_app.py"
PAGE_NAMES = ["analysis", "batch", "history", "settings"]


def open_app() -> AppTest:
    """アプリ全体を起動する"""
    return AppTest.from_file(str(APP_PATH), default_timeout=RUN_TIMEOUT_SECONDS).run()


class TestStreamlitApp:
    """アプリ起動時の表示のテストクラス"""

    def test_起動すると図面解析ページと使用モデルが表示される(self, config):
        """設定ファイルを読み込み、最初のページとサイドバーの状態を表示することをテスト"""
        app = open_app()

        assert not app.exception
        assert "図面解析" in app.title[0].value
        sidebar = messages(app.sidebar.caption)
        assert "APIキー設定済み" in sidebar
        assert TEST_MODEL in sidebar

    def test_APIキーがなければサイドバーに表示する(self, config):
        """APIキー未設定の状態がサイドバーで分かることをテスト"""
        config.update("openai.api_key", API_KEY_PLACEHOLDER)

        app = open_app()

        assert not app.exception
        assert "APIキー未設定" in messages(app.sidebar.caption)


@pytest.mark.parametrize("page_name", PAGE_NAMES)
def test_設定が読み込めない場合は各ページでエラーを表示する(open_page, page_name):
    """設定がない状態でも例外で落ちず、原因を表示することをテスト"""
    app = open_page(page_name, page_config=None)

    assert "設定ファイルが読み込まれていません" in messages(app.error)


@pytest.mark.parametrize("page_name", ["analysis", "batch"])
def test_APIキー未設定の警告は実在する設定ページを案内する(open_page, config, page_name):
    """APIキーの設定場所として、メニューにある「設定」ページを案内することをテスト"""
    config.set("openai.api_key", API_KEY_PLACEHOLDER)

    app = open_page(page_name)

    assert "「設定」ページで設定してください" in messages(app.warning)
