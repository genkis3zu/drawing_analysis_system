# src/ui/views/history.py

from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import streamlit as st

from src.models.analysis_result import AnalysisResult
from src.ui.result_views import show_results
from src.utils.config import SystemConfig
from src.utils.database import DatabaseManager

# 履歴の表示件数の選択肢
HISTORY_LIMIT_OPTIONS = [50, 200, 1000]


def sort_by_batch(results: List[AnalysisResult]) -> List[AnalysisResult]:
    """履歴を「新しく解析したフォルダ順 → 図面名 → ページ順」に並べ替える
    
    並列解析では保存順がページ順と一致しないため、同じフォルダの図面をまとめて並べる。
    
    Args:
        results: 解析結果のリスト
        
    Returns:
        List[AnalysisResult]: 並べ替えた解析結果
    """
    latest_by_folder: Dict[Path, datetime] = {}
    for result in results:
        folder = Path(result.drawing_path).parent
        latest_by_folder[folder] = max(latest_by_folder.get(folder, result.created_at), result.created_at)
    
    return sorted(
        results,
        key=lambda result: (
            -latest_by_folder[Path(result.drawing_path).parent].timestamp(),
            result.drawing_path,
            result.page
        )
    )


def show() -> None:
    """解析履歴ページを表示"""

    st.title("🕘 解析履歴")
    st.markdown("これまでに解析した図面の結果を確認・修正し、まとめてダウンロードできます。")

    config: Optional[SystemConfig] = st.session_state.get('config')
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    filter_column, limit_column = st.columns([3, 1])
    keyword = filter_column.text_input("図面名で絞り込み:", placeholder="例: bracket")
    limit = limit_column.selectbox("表示件数（新しい順）:", HISTORY_LIMIT_OPTIONS)

    database = DatabaseManager(config.get_database_config()['path'])
    results = [AnalysisResult.from_record(record) for record in database.get_analysis_results(limit)]

    if keyword.strip():
        results = [
            result for result in results
            if keyword.strip().lower() in Path(result.drawing_path).name.lower()
        ]

    if not results:
        st.info("該当する解析履歴がありません。")
        return
    
    results = sort_by_batch(results)

    show_results(results, config, key_prefix="history", allow_delete=True)
