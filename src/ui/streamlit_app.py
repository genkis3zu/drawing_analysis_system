# src/ui/streamlit_app.py

"""A4図面解析システム Web UIのエントリーポイント

起動: python main.py ui（内部で streamlit run src/ui/streamlit_app.py を実行）
"""

import sys
from pathlib import Path

import streamlit as st

# プロジェクトルートをパスに追加
project_root = Path(__file__).parent.parent.parent
sys.path.append(str(project_root))

from src.ui.views import analysis, batch, history, settings  # noqa: E402
from src.utils.config import SystemConfig  # noqa: E402
from src.utils.logging_setup import setup_logging  # noqa: E402

APP_TITLE = "A4図面解析システム"
APP_ICON = "📐"


def initialize_session_state() -> None:
    """セッション状態を初期化（設定の読み込みとログ設定）"""

    if 'config' not in st.session_state:
        try:
            st.session_state.config = SystemConfig()
            setup_logging(st.session_state.config)
        except Exception as e:
            st.error(f"設定ファイル読み込みエラー: {e}")
            st.session_state.config = None


def show_sidebar_status() -> None:
    """サイドバーにAPIキーと使用モデルの状態を表示"""

    config = st.session_state.get('config')
    if not config:
        return

    with st.sidebar:
        st.divider()
        if config.is_api_key_configured():
            st.caption(f"🟢 APIキー設定済み\n\nモデル: `{config.get_model()}`")
        else:
            st.caption("🔴 APIキー未設定（「設定」ページで設定）")


def main() -> None:
    """メインアプリケーション"""

    st.set_page_config(page_title=APP_TITLE, page_icon=APP_ICON, layout="wide")
    initialize_session_state()

    navigation = st.navigation([
        st.Page(analysis.show, title="図面解析", icon="🔍", url_path="analysis", default=True),
        st.Page(batch.show, title="フォルダ一括処理", icon="📁", url_path="batch"),
        st.Page(history.show, title="解析履歴", icon="🕘", url_path="history"),
        st.Page(settings.show, title="設定", icon="⚙️", url_path="settings"),
    ])
    show_sidebar_status()
    navigation.run()


if __name__ == "__main__":
    main()
