# src/ui/views/__init__.py

"""
Streamlit ページモジュール

各機能別のページを提供します。
- 図面解析ページ（アップロードして解析）
- フォルダ一括処理ページ
- 解析履歴ページ
- 設定ページ
"""

from . import analysis
from . import batch
from . import history
from . import settings

__all__ = [
    "analysis",
    "batch",
    "history",
    "settings"
]
