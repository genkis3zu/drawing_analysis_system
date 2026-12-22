# src/ui/views/analysis.py

import shutil
import tempfile
from pathlib import Path
from typing import Any, List, Optional

import pandas as pd
import streamlit as st

from src.core.agent import create_agent_from_config
from src.models.analysis_result import AnalysisResult
from src.ui.components import NotificationManager
from src.utils.config import SystemConfig
from src.utils.excel_manager import ExcelManager

# ブラウザ上でそのままプレビューできる形式
PREVIEWABLE_SUFFIXES = {'.png', '.jpg', '.jpeg'}

# 結果テーブルの列名
COLUMN_FIELD = 'フィールド'
COLUMN_VALUE = '値'
COLUMN_CONFIDENCE = '信頼度'
COLUMN_METHOD = '抽出方法'

EXCEL_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def show() -> None:
    """図面解析ページを表示"""

    st.title("🔍 図面解析")

    config: Optional[SystemConfig] = st.session_state.get('config')
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    if not config.is_api_key_configured():
        st.warning("⚠️ OpenAI APIキーが設定されていません。「システム設定」ページで設定してください。")

    upload_types = [suffix.lstrip('.') for suffix in config.get_supported_formats()]
    uploaded_file = st.file_uploader("図面ファイルをアップロード", type=upload_types)
    if uploaded_file is None:
        # サイドバーで選択されたファイルも使えるようにする
        uploaded_file = st.session_state.get('uploaded_file')

    if uploaded_file is not None:
        _show_preview(uploaded_file)

        if st.button("🚀 解析開始", type="primary", key="start_analysis"):
            _run_analysis(config, uploaded_file)

    result = st.session_state.get('analysis_results')
    if result is not None:
        _show_result(config, result)


def _show_preview(uploaded_file: Any) -> None:
    """アップロードされた図面のプレビューを表示"""

    if Path(uploaded_file.name).suffix.lower() in PREVIEWABLE_SUFFIXES:
        with st.expander(f"📄 {uploaded_file.name}", expanded=True):
            st.image(uploaded_file, caption="アップロードされた図面", width='stretch')
    else:
        st.info(f"📄 {uploaded_file.name}（この形式はプレビューできませんが解析できます）")


def _run_analysis(config: SystemConfig, uploaded_file: Any) -> None:
    """アップロードされた図面を解析し、結果をセッションに保存する"""

    temp_root = Path(config.get('files.temp_directory', 'data/temp'))
    temp_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(dir=temp_root))

    try:
        st.session_state.processing_status = '処理中'

        # 元のファイル名のまま一時ディレクトリに保存する
        drawing_path = work_dir / Path(uploaded_file.name).name
        drawing_path.write_bytes(uploaded_file.getvalue())

        agent = create_agent_from_config(config)
        with st.spinner(f"図面を解析中...（モデル: {agent.model}）"):
            result = agent.analyze_drawing(str(drawing_path))

        st.session_state.analysis_results = result
        st.session_state.processing_status = '完了'
        NotificationManager.show_success("解析が完了しました")

    except Exception as e:
        st.session_state.processing_status = 'エラー'
        NotificationManager.show_error(f"解析エラー: {e}")

    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _show_result(config: SystemConfig, result: AnalysisResult) -> None:
    """解析結果を表示（値の修正とExcelダウンロードを含む）"""

    st.subheader(f"📊 解析結果: {Path(result.drawing_path).name}")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("平均信頼度", f"{result.confidence_score:.1%}")
    col2.metric("抽出フィールド", len(result.extracted_data))
    col3.metric("処理時間", f"{result.processing_metrics.processing_time:.1f}秒")
    col4.metric("使用トークン", f"{result.processing_metrics.tokens_used:,}")

    if result.a4_info and not result.a4_info.get('is_valid_a4', True):
        st.warning("⚠️ A4サイズ（210×297mm）として検証できませんでした。解析精度が下がる可能性があります。")

    if not result.extracted_data:
        st.info("抽出されたデータがありません")
        return

    threshold = config.get('extraction.confidence_threshold', 0.7)
    low_confidence_fields = [
        name for name, field in result.extracted_data.items() if field.confidence < threshold
    ]
    if low_confidence_fields:
        st.warning(f"信頼度が{threshold:.0%}未満のフィールド: {', '.join(low_confidence_fields)}（値を確認してください）")

    table = pd.DataFrame([
        {
            COLUMN_FIELD: name,
            COLUMN_VALUE: _to_display_text(field.value),
            COLUMN_CONFIDENCE: field.confidence,
            COLUMN_METHOD: field.extraction_method.value
        }
        for name, field in result.extracted_data.items()
    ])

    edited = st.data_editor(
        table,
        width='stretch',
        hide_index=True,
        disabled=[COLUMN_FIELD, COLUMN_CONFIDENCE, COLUMN_METHOD],
        column_config={
            COLUMN_CONFIDENCE: st.column_config.ProgressColumn(
                COLUMN_CONFIDENCE, min_value=0.0, max_value=1.0, format="%.2f"
            )
        },
        key=f"result_editor_{result.result_id}"
    )

    changed_fields = _find_changed_fields(table, edited)
    if changed_fields and st.button(f"✏️ 修正を反映（{len(changed_fields)}件）"):
        for field_name in changed_fields:
            new_value = edited.loc[edited[COLUMN_FIELD] == field_name, COLUMN_VALUE].iloc[0]
            result.update_field(field_name, new_value)
        st.session_state.analysis_results = result
        st.rerun()

    st.download_button(
        label="📥 Excelでダウンロード",
        data=_build_excel_report(result),
        file_name=f"{Path(result.drawing_path).stem}_analysis.xlsx",
        mime=EXCEL_MIME_TYPE
    )


def _to_display_text(value: Any) -> str:
    """抽出値を表の編集用テキストに変換"""

    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return ', '.join(str(item) for item in value)
    return str(value)


def _find_changed_fields(original: pd.DataFrame, edited: pd.DataFrame) -> List[str]:
    """値が編集されたフィールド名を返す"""

    changed = original[COLUMN_VALUE].fillna('') != edited[COLUMN_VALUE].fillna('')
    return original.loc[changed, COLUMN_FIELD].tolist()


def _build_excel_report(result: AnalysisResult) -> bytes:
    """解析結果のExcelレポートを作成してバイト列で返す"""

    with tempfile.TemporaryDirectory() as temp_dir:
        excel_manager = ExcelManager({
            "output_dir": temp_dir,
            "template_dir": temp_dir
        })
        report_path = excel_manager.create_analysis_report(result, str(Path(temp_dir) / "report.xlsx"))
        return Path(report_path).read_bytes()
