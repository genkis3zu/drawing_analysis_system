# src/ui/result_views.py

"""解析結果の表示部品（一覧表・図面と並べた確認画面・ダウンロード）

図面解析・フォルダ一括処理・解析履歴の各ページで共通して使用する。
"""

import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import pandas as pd
import streamlit as st

from src.models.analysis_result import AnalysisResult
from src.utils.config import SystemConfig
from src.utils.database import DatabaseManager
from src.utils.excel_manager import ExcelManager
from src.utils.image_processor import A4ImageProcessor
from src.utils.ledger import (
    COLUMN_CONFIDENCE, COLUMN_MISSING, COLUMN_REVIEW,
    build_ledger_rows, collect_field_names, format_value, ledger_to_csv
)

# 確認画面に表示する図面プレビューの長辺（ピクセル）
PREVIEW_MAX_EDGE_PX = 1600

# キャッシュするプレビューの最大数
PREVIEW_CACHE_ENTRIES = 64

# 確認画面の列幅の比率（図面 : 抽出結果）
REVIEW_COLUMN_RATIO = [3, 2]

# 信頼度を百分率で表示するための倍率と書式
PERCENT_SCALE = 100
PERCENT_FORMAT = "%.0f%%"

# 確認画面の表の列名
COLUMN_FIELD = 'フィールド'
COLUMN_VALUE = '値'
COLUMN_FIELD_CONFIDENCE = '信頼度'
COLUMN_SOURCE_TEXT = '図面上の表記'

EXCEL_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
CSV_MIME_TYPE = 'text/csv'


@st.cache_data(max_entries=PREVIEW_CACHE_ENTRIES, show_spinner=False)
def _load_preview(drawing_path: str, page: int, modified_time: float) -> Optional[bytes]:
    """図面のプレビュー画像を作成する（modified_time はキャッシュ無効化用）"""
    try:
        image_bytes, _ = A4ImageProcessor().prepare_image_for_upload(
            drawing_path, PREVIEW_MAX_EDGE_PX, page
        )
        return image_bytes
    except ValueError:
        return None


def load_preview(result: AnalysisResult) -> Optional[bytes]:
    """解析結果に対応する図面のプレビュー画像を返す（元ファイルがなければ None）"""
    path = Path(result.drawing_path)
    if not path.is_file():
        return None
    return _load_preview(str(path), result.page, path.stat().st_mtime)


def build_excel_report(
    results: List[AnalysisResult],
    field_names: List[str],
    confidence_threshold: float
) -> bytes:
    """解析結果のExcelレポート（一覧・サマリー・図面ごとの詳細）を作成する"""
    with tempfile.TemporaryDirectory() as temp_dir:
        excel_manager = ExcelManager({"output_dir": temp_dir, "template_dir": temp_dir})
        report_path = excel_manager.export_batch_results(
            results,
            Path(temp_dir) / "report.xlsx",
            field_names=field_names,
            confidence_threshold=confidence_threshold
        )
        return Path(report_path).read_bytes()


def show_results(
    results: List[AnalysisResult],
    config: SystemConfig,
    key_prefix: str,
    allow_delete: bool = False
) -> None:
    """解析結果の一覧・ダウンロード・確認画面を表示する

    Args:
        results: 表示する解析結果
        config: システム設定
        key_prefix: ページごとにウィジェットのキーを分けるための接頭辞
        allow_delete: 確認中の結果を履歴から削除するボタンを表示するか
    """
    threshold = float(config.get('extraction.confidence_threshold'))
    field_names = collect_field_names(results, config.get_extraction_fields())
    rows = build_ledger_rows(results, field_names, threshold)

    review_count = sum(1 for row in rows if row[COLUMN_REVIEW])
    average_confidence = sum(result.confidence_score for result in results) / len(results)

    col1, col2, col3 = st.columns(3)
    col1.metric("図面数", len(results))
    col2.metric("要確認の図面", review_count)
    col3.metric("平均信頼度", f"{average_confidence:.0%}")

    ledger_table = pd.DataFrame(rows)
    ledger_table[COLUMN_CONFIDENCE] = ledger_table[COLUMN_CONFIDENCE] * PERCENT_SCALE
    st.dataframe(
        ledger_table,
        width='stretch',
        hide_index=True,
        column_config={
            COLUMN_CONFIDENCE: st.column_config.ProgressColumn(
                COLUMN_CONFIDENCE, min_value=0, max_value=PERCENT_SCALE, format=PERCENT_FORMAT
            )
        }
    )
    st.caption(
        f"「{COLUMN_REVIEW}」は信頼度が{threshold:.0%}未満のフィールド、"
        f"「{COLUMN_MISSING}」は図面から値を読み取れなかったフィールドです。"
    )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    col_excel, col_csv, _ = st.columns([1, 1, 2])
    col_excel.download_button(
        "📥 Excelでダウンロード",
        data=build_excel_report(results, field_names, threshold),
        file_name=f"drawing_analysis_{timestamp}.xlsx",
        mime=EXCEL_MIME_TYPE,
        key=f"{key_prefix}_download_excel",
        width='stretch'
    )
    col_csv.download_button(
        "📥 CSVでダウンロード",
        data=ledger_to_csv(rows, field_names),
        file_name=f"drawing_analysis_{timestamp}.csv",
        mime=CSV_MIME_TYPE,
        key=f"{key_prefix}_download_csv",
        width='stretch'
    )

    st.subheader("🔎 図面と並べて確認・修正")
    selected_index = st.selectbox(
        "確認する図面:",
        range(len(results)),
        format_func=lambda index: (
            f"{results[index].drawing_name}　⚠️ 要確認" if rows[index][COLUMN_REVIEW]
            else results[index].drawing_name
        ),
        key=f"{key_prefix}_review_select"
    )
    _show_review(results[selected_index], config, threshold, key_prefix, allow_delete)


def _show_review(
    result: AnalysisResult,
    config: SystemConfig,
    threshold: float,
    key_prefix: str,
    allow_delete: bool
) -> None:
    """図面のプレビューと抽出結果を並べて表示し、値の修正を受け付ける"""

    image_column, data_column = st.columns(REVIEW_COLUMN_RATIO)

    with image_column:
        preview = load_preview(result)
        if preview:
            st.image(preview, caption=result.drawing_name, width='stretch')
        else:
            st.info("元の図面ファイルが見つからないため、プレビューを表示できません。")

    with data_column:
        if result.a4_info and not result.a4_info.get('is_valid_a4', True):
            st.warning("A4サイズ（210×297mm）として検証できませんでした。")

        notes = result.metadata.get('notes')
        if notes:
            st.info(f"AIのメモ: {notes}")

        table = pd.DataFrame([
            {
                COLUMN_FIELD: name,
                COLUMN_VALUE: format_value(field.value),
                COLUMN_FIELD_CONFIDENCE: field.confidence * PERCENT_SCALE,
                COLUMN_SOURCE_TEXT: field.raw_value or ''
            }
            for name, field in result.extracted_data.items()
        ])

        edited = st.data_editor(
            table,
            width='stretch',
            hide_index=True,
            disabled=[COLUMN_FIELD, COLUMN_FIELD_CONFIDENCE, COLUMN_SOURCE_TEXT],
            column_config={
                COLUMN_FIELD_CONFIDENCE: st.column_config.ProgressColumn(
                    COLUMN_FIELD_CONFIDENCE, min_value=0, max_value=PERCENT_SCALE, format=PERCENT_FORMAT
                )
            },
            key=f"{key_prefix}_editor_{result.result_id}"
        )
        st.caption(f"「{COLUMN_VALUE}」の列は直接編集できます。信頼度{threshold:.0%}未満の値は図面と見比べてください。")

        edited_values = dict(zip(edited[COLUMN_FIELD], edited[COLUMN_VALUE].fillna('')))
        pending_changes = [
            name for name, field in result.extracted_data.items()
            if edited_values.get(name, '') != format_value(field.value)
        ]

        save_column, delete_column = st.columns(2)
        if save_column.button(
            f"💾 修正を保存（{len(pending_changes)}件）",
            type="primary",
            disabled=not pending_changes,
            key=f"{key_prefix}_save_{result.result_id}",
            width='stretch'
        ):
            result.apply_edits({name: edited_values[name] for name in pending_changes})
            _save_edits(config, result)
            st.rerun()

        if allow_delete and delete_column.button(
            "🗑️ 履歴から削除",
            key=f"{key_prefix}_delete_{result.result_id}",
            width='stretch'
        ):
            _create_database(config).delete_analysis_results([int(result.result_id)])
            st.rerun()


def _create_database(config: SystemConfig) -> DatabaseManager:
    """設定のデータベースに接続する"""
    return DatabaseManager(config.get_database_config()['path'])


def _save_edits(config: SystemConfig, result: AnalysisResult) -> None:
    """修正後の解析結果をデータベースに保存する（保存済みの結果のみ）"""
    if not str(result.result_id).isdigit():
        return
    _create_database(config).update_analysis_result(
        int(result.result_id),
        {name: field.to_dict() for name, field in result.extracted_data.items()},
        result.confidence_score
    )
