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

from src.core.agent import create_agent_from_config
from src.models.analysis_result import AnalysisResult, ExtractionResult
from src.utils.config import SystemConfig
from src.utils.database import DatabaseManager
from src.utils.excel_manager import ExcelManager
from src.utils.image_processor import A4ImageProcessor
from src.utils.ledger import (
    COLUMN_CONFIDENCE, COLUMN_MISSING, COLUMN_REVIEW, COLUMN_VERIFIED,
    STAT_ACCURACY, STAT_CONFIDENCE, STAT_VERIFIED,
    build_field_statistics, build_ledger_rows, collect_field_names, format_value, ledger_to_csv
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

# 集計できない値の表示
NO_VALUE_TEXT = '-'

# 確認画面の表の列名
COLUMN_FIELD = 'フィールド'
COLUMN_VALUE = '値'
COLUMN_FIELD_CONFIDENCE = 'AIの信頼度'
COLUMN_STATUS = '状態'
COLUMN_SOURCE_TEXT = '図面上の表記'

# 確認画面の「状態」列の表示
STATUS_CORRECTED = '✎ 修正'
STATUS_VERIFIED = '✓ 確認'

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
    verified_count = sum(1 for row in rows if row[COLUMN_VERIFIED])
    average_confidence = sum(result.confidence_score for result in results) / len(results)

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("図面数", len(results))
    col2.metric("要確認の図面", review_count)
    col3.metric("確認済みの図面", verified_count)
    col4.metric("平均信頼度", f"{average_confidence:.0%}")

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
        f"「{COLUMN_MISSING}」は図面から値を読み取れなかったフィールド、"
        f"「{COLUMN_VERIFIED}」は人がすべての値を確認した図面です。"
    )

    _show_field_statistics(results, field_names)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    col_excel, col_csv, _ = st.columns([1, 1, 2])
    # ファイルの中身はボタンが押されたときに作る（履歴が多いとExcelの作成に数秒かかるため）
    col_excel.download_button(
        "📥 Excelでダウンロード",
        data=lambda: build_excel_report(results, field_names, threshold),
        file_name=f"drawing_analysis_{timestamp}.xlsx",
        mime=EXCEL_MIME_TYPE,
        on_click="ignore",
        key=f"{key_prefix}_download_excel",
        width='stretch'
    )
    col_csv.download_button(
        "📥 CSVでダウンロード",
        data=lambda: ledger_to_csv(rows, field_names),
        file_name=f"drawing_analysis_{timestamp}.csv",
        mime=CSV_MIME_TYPE,
        on_click="ignore",
        key=f"{key_prefix}_download_csv",
        width='stretch'
    )

    st.subheader("🔎 図面と並べて確認・修正")
    # 選択肢の表示名は固定にする（状態で変えると、確認後も古い表示が残ることがあるため）
    selected_index = st.selectbox(
        "確認する図面:",
        range(len(results)),
        format_func=lambda index: results[index].drawing_name,
        key=f"{key_prefix}_review_select"
    )
    # 状態の表示領域は常に確保する（表示の有無で後続の要素の位置が変わらないようにする）
    status_area = st.container()
    selected_row = rows[selected_index]
    if selected_row[COLUMN_VERIFIED]:
        status_area.success("✓ この図面は確認済みです")
    elif selected_row[COLUMN_REVIEW]:
        status_area.warning(f"⚠️ 要確認のフィールド: {selected_row[COLUMN_REVIEW]}")
    _show_review(results, selected_index, config, threshold, key_prefix, allow_delete)


def _show_field_statistics(results: List[AnalysisResult], field_names: List[str]) -> None:
    """フィールド別の抽出状況と正解率を表示する"""

    statistics = build_field_statistics(results, field_names)
    has_verified = any(row[STAT_VERIFIED] for row in statistics)

    with st.expander("📈 フィールド別の精度", expanded=False):
        if not has_verified:
            st.info(
                "図面を確認して「確認済みにする」を押すと、フィールドごとの正解率がここに表示されます。"
                "正解率の低いフィールドは「設定 → 抽出フィールド」のヒントを見直してください。"
            )

        # 集計できない値（None）を数値列に入れると NaN になるため、先に表示用の文字列にする
        table = pd.DataFrame([
            {
                **row,
                STAT_ACCURACY: _format_ratio(row[STAT_ACCURACY]),
                STAT_CONFIDENCE: _format_ratio(row[STAT_CONFIDENCE])
            }
            for row in statistics
        ])
        st.dataframe(table, width='stretch', hide_index=True)
        st.caption(
            f"「{STAT_ACCURACY}」は、確認済みのフィールドのうちAIの値を修正せずに済んだ割合です"
            f"（確認済みが0件のフィールドは「{NO_VALUE_TEXT}」）。"
        )


def _show_review(
    results: List[AnalysisResult],
    index: int,
    config: SystemConfig,
    threshold: float,
    key_prefix: str,
    allow_delete: bool
) -> None:
    """図面のプレビューと抽出結果を並べて表示し、値の修正・確認・再解析を受け付ける

    Args:
        results: 表示中の解析結果のリスト（再解析した結果で該当要素を置き換える）
        index: 確認する解析結果の位置
        config: システム設定
        threshold: 要確認とする信頼度の閾値
        key_prefix: ウィジェットのキーの接頭辞
        allow_delete: 履歴から削除するボタンを表示するか
    """

    result = results[index]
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
                COLUMN_FIELD_CONFIDENCE: field.ai_confidence * PERCENT_SCALE,
                COLUMN_STATUS: _field_status(field),
                COLUMN_SOURCE_TEXT: field.raw_value or ''
            }
            for name, field in result.extracted_data.items()
        ], columns=[COLUMN_FIELD, COLUMN_VALUE, COLUMN_FIELD_CONFIDENCE, COLUMN_STATUS, COLUMN_SOURCE_TEXT])

        if table.empty:
            st.info("この図面からは値を抽出できませんでした。「設定 → 抽出フィールド」で読み取る項目を指定してください。")

        edited = st.data_editor(
            table,
            width='stretch',
            hide_index=True,
            disabled=[COLUMN_FIELD, COLUMN_FIELD_CONFIDENCE, COLUMN_STATUS, COLUMN_SOURCE_TEXT],
            column_config={
                COLUMN_FIELD_CONFIDENCE: st.column_config.ProgressColumn(
                    COLUMN_FIELD_CONFIDENCE, min_value=0, max_value=PERCENT_SCALE, format=PERCENT_FORMAT
                )
            },
            key=f"{key_prefix}_editor_{result.result_id}"
        )
        st.caption(
            f"「{COLUMN_VALUE}」の列は直接編集できます。"
            f"{COLUMN_FIELD_CONFIDENCE}が{threshold:.0%}未満で未確認の値は、図面と見比べてください。"
        )

        edited_values = dict(zip(edited[COLUMN_FIELD], edited[COLUMN_VALUE].fillna('')))
        pending_changes = [
            name for name, field in result.extracted_data.items()
            if edited_values.get(name, '') != format_value(field.value)
        ]

        save_column, verify_column = st.columns(2)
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

        if verify_column.button(
            "✅ 確認済みにする",
            disabled=result.is_fully_verified and not pending_changes,
            help="図面と見比べて問題がなければ押してください。編集中の修正も一緒に保存し、正解率の集計対象になります",
            key=f"{key_prefix}_verify_{result.result_id}",
            width='stretch'
        ):
            result.apply_edits({name: edited_values[name] for name in pending_changes})
            result.mark_verified()
            _save_edits(config, result)
            st.rerun()

        reanalyze_column, delete_column = st.columns(2)
        if reanalyze_column.button(
            "🔄 再解析",
            disabled=not Path(result.drawing_path).is_file(),
            help="現在の抽出フィールドとヒントで、この図面をもう一度解析します（新しい結果として履歴に追加されます）",
            key=f"{key_prefix}_reanalyze_{result.result_id}",
            width='stretch'
        ):
            _reanalyze(results, index, config)

        if allow_delete and delete_column.button(
            "🗑️ 履歴から削除",
            key=f"{key_prefix}_delete_{result.result_id}",
            width='stretch'
        ):
            _create_database(config).delete_analysis_results([int(result.result_id)])
            st.rerun()


def _reanalyze(results: List[AnalysisResult], index: int, config: SystemConfig) -> None:
    """図面を現在の設定で再解析し、一覧の該当結果を置き換える"""

    result = results[index]
    try:
        agent = create_agent_from_config(config)
        with st.spinner(f"{result.drawing_name} を再解析中...（モデル: {agent.model}）"):
            results[index] = agent.analyze_drawing(result.drawing_path, page=result.page)
    except Exception as e:
        st.error(f"再解析エラー: {e}")
        return
    st.rerun()


def _format_ratio(value: Optional[float]) -> str:
    """割合を百分率の文字列にする（集計できない場合は「-」）"""
    return NO_VALUE_TEXT if value is None else f"{value:.0%}"


def _field_status(field: ExtractionResult) -> str:
    """確認画面の「状態」列に表示する文言を返す"""
    if field.is_corrected:
        return STATUS_CORRECTED
    if field.is_verified:
        return STATUS_VERIFIED
    return ''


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
