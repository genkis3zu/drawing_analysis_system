# src/ui/views/batch.py

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from src.core.agent import create_agent_from_config
from src.ui.components import NotificationManager
from src.utils.batch_processor import BatchProcessor
from src.utils.config import SystemConfig

# 並列処理数・リトライ回数の入力範囲
MAX_WORKERS_LIMIT = 8
MAX_RETRY_LIMIT = 5

# ファイルサイズ表示用
BYTES_PER_KB = 1024

EXCEL_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def show() -> None:
    """バッチ処理ページを表示"""

    st.title("🔄 バッチ処理")
    st.markdown("ディレクトリ内の図面ファイルを一括で解析し、Excelレポートを作成します。")

    config: Optional[SystemConfig] = st.session_state.get('config')
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    if not config.is_api_key_configured():
        st.warning("⚠️ OpenAI APIキーが設定されていません。「システム設定」ページで設定してください。")

    processing_config = config.get_processing_config()
    supported_formats = config.get_supported_formats()

    st.subheader("📂 ディレクトリ設定")
    input_directory = st.text_input(
        "入力ディレクトリ:",
        value=config.get('files.input_directory', 'data/input'),
        help="処理対象の図面ファイルがあるディレクトリ"
    )
    output_directory = st.text_input(
        "出力ディレクトリ:",
        value=config.get('files.output_directory', 'data/output'),
        help="Excelレポートを保存するディレクトリ"
    )

    target_files = _find_target_files(input_directory, supported_formats)
    _show_file_list(input_directory, target_files, supported_formats)

    st.subheader("⚙️ バッチ処理設定")
    col1, col2 = st.columns(2)
    with col1:
        max_workers = st.number_input(
            "並列処理数:",
            min_value=1,
            max_value=MAX_WORKERS_LIMIT,
            value=min(int(processing_config['max_workers']), MAX_WORKERS_LIMIT),
            help="同時に解析するファイル数（APIのレート制限に合わせて調整）"
        )
    with col2:
        retry_attempts = st.number_input(
            "リトライ回数:",
            min_value=0,
            max_value=MAX_RETRY_LIMIT,
            value=min(int(processing_config['retry_attempts']), MAX_RETRY_LIMIT),
            help="解析に失敗したファイルを再試行する回数"
        )

    st.markdown("---")

    if st.button(
        "🚀 バッチ処理開始",
        type="primary",
        width='stretch',
        disabled=not target_files
    ):
        _execute_batch(
            config,
            input_directory,
            output_directory,
            supported_formats,
            max_workers=int(max_workers),
            retry_attempts=int(retry_attempts)
        )

    summary = st.session_state.get('batch_results')
    if summary:
        _show_summary(summary)


def _find_target_files(input_directory: str, supported_formats: List[str]) -> List[Path]:
    """入力ディレクトリ内の処理対象ファイルを返す"""

    input_path = Path(input_directory)
    if not input_path.is_dir():
        return []

    suffixes = {suffix.lower() for suffix in supported_formats}
    return sorted(
        (path for path in input_path.iterdir() if path.is_file() and path.suffix.lower() in suffixes),
        key=lambda path: path.name
    )


def _show_file_list(input_directory: str, target_files: List[Path], supported_formats: List[str]) -> None:
    """処理対象ファイル一覧を表示"""

    if not Path(input_directory).is_dir():
        st.error("❌ 入力ディレクトリが存在しません")
        return

    if not target_files:
        st.warning(f"対応ファイルが見つかりません（対応形式: {', '.join(supported_formats)}）")
        return

    st.success(f"✅ 処理対象: {len(target_files)}ファイル")
    with st.expander("📋 処理対象ファイル一覧", expanded=False):
        file_table = pd.DataFrame([
            {
                'ファイル名': path.name,
                'サイズ': f"{path.stat().st_size / BYTES_PER_KB:.1f} KB",
                '更新日': datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
            }
            for path in target_files
        ])
        st.dataframe(file_table, width='stretch', hide_index=True)


def _execute_batch(
    config: SystemConfig,
    input_directory: str,
    output_directory: str,
    supported_formats: List[str],
    max_workers: int,
    retry_attempts: int
) -> None:
    """バッチ処理を実行し、サマリーをセッションに保存する"""

    try:
        agent = create_agent_from_config(config)
        processor = BatchProcessor({
            'input_dir': input_directory,
            'output_dir': output_directory,
            'max_workers': max_workers,
            'batch_size': config.get_processing_config()['batch_size'],
            'supported_formats': supported_formats,
            'retry_count': retry_attempts
        })

        progress_bar = st.progress(0.0)
        status_text = st.empty()
        status_text.text(f"バッチ処理を開始しています...（モデル: {agent.model}）")

        def update_progress(current: int, total: int, filename: str) -> None:
            progress_bar.progress(current / total)
            status_text.text(f"処理済み: {current}/{total}（{filename}）")

        st.session_state.processing_status = '処理中'
        summary = processor.run(agent, progress_callback=update_progress)

        st.session_state.batch_results = summary
        st.session_state.processing_status = '完了'
        status_text.empty()
        NotificationManager.show_success("バッチ処理が完了しました")

    except Exception as e:
        st.session_state.processing_status = 'エラー'
        NotificationManager.show_error(f"バッチ処理エラー: {e}")


def _show_summary(summary: Dict[str, Any]) -> None:
    """バッチ処理結果を表示"""

    st.subheader("📊 処理結果")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("処理ファイル数", summary['total_files'])
    col2.metric("成功", summary['successful_files'])
    col3.metric("エラー", summary['error_files'])
    col4.metric("処理時間", f"{summary['total_time']:.0f}秒")

    st.metric("平均信頼度", f"{summary['average_confidence']:.1%}")

    if summary['file_results']:
        result_table = pd.DataFrame([
            {
                'ファイル名': Path(file_result['file_path']).name,
                '状態': '成功' if file_result['success'] else 'エラー',
                '信頼度': f"{file_result['confidence']:.1%}" if file_result['success'] else '-',
                '抽出フィールド数': file_result['field_count'],
                'エラー詳細': file_result['error'] or '-'
            }
            for file_result in summary['file_results']
        ])
        st.dataframe(result_table, width='stretch', hide_index=True)

    report_path = summary.get('report_path')
    if report_path and Path(report_path).is_file():
        st.info(f"Excelレポート: {report_path}")
        st.download_button(
            label="📥 Excelレポートをダウンロード",
            data=Path(report_path).read_bytes(),
            file_name=Path(report_path).name,
            mime=EXCEL_MIME_TYPE
        )
