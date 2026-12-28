# src/ui/components.py

import streamlit as st


class NotificationManager:
    """通知管理クラス"""

    @staticmethod
    def show_success(message: str) -> None:
        """成功通知を表示"""
        st.success(message)

    @staticmethod
    def show_error(message: str) -> None:
        """エラー通知を表示"""
        st.error(message)
