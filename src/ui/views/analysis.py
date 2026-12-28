# src/ui/views/analysis.py

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from src.core.agent import create_agent_from_config
from src.ui.result_views import show_results
from src.utils.batch_processor import create_batch_processor
from src.utils.config import SystemConfig

# セッションに保持する解析結果・エラーのキー
SESSION_RESULTS = 'analysis_results'
SESSION_ERRORS = 'analysis_errors'
SESSION_SKIPPED_PAGES = 'analysis_skipped_pages'

# 画面に列挙する抽出フィールド名の区切り
FIELD_SEPARATOR = '、'

# 同名ファイルに付ける連番の開始値（2つ目のファイルが name_2 になる）
FIRST_DUPLICATE_NUMBER = 2


def show() -> None:
    """図面解析ページを表示"""

    st.title("🔍 図面解析")
    st.markdown("図面をアップロードすると、AIが表題欄や寸法を読み取って一覧表にまとめます。")

    config: Optional[SystemConfig] = st.session_state.get('config')
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    if not config.is_api_key_configured():
        st.warning("⚠️ OpenAI APIキーが設定されていません。「設定」ページで設定してください。")

    fields = config.get_extraction_fields()
    st.caption(
        f"抽出するフィールド: {FIELD_SEPARATOR.join(fields) if fields else '（指定なし：AIが主要項目を判断）'}"
        "　※「設定」ページで変更できます"
    )

    upload_types = [suffix.lstrip('.') for suffix in config.get_supported_formats()]
    uploaded_files = st.file_uploader(
        "図面ファイル（複数選択可。PDF・TIFFは1ページを1図面として解析）",
        type=upload_types,
        accept_multiple_files=True
    )

    if uploaded_files and st.button(
        f"🚀 解析開始（{len(uploaded_files)}ファイル）", type="primary", key="start_analysis"
    ):
        _run_analysis(config, uploaded_files)

    _show_errors(config)

    results = st.session_state.get(SESSION_RESULTS)
    if results:
        st.divider()
        show_results(results, config, key_prefix="analysis")


def _save_uploads(config: SystemConfig, uploaded_files: List[Any]) -> Path:
    """アップロードされた図面を保存し、保存先ディレクトリを返す

    履歴ページから図面を見返せるよう、解析後も削除せずに保持する。
    """
    upload_root = Path(config.get('files.upload_directory', 'data/uploads'))
    upload_dir = upload_root / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    upload_dir.mkdir(parents=True, exist_ok=True)

    for uploaded_file in uploaded_files:
        # ディレクトリ成分を取り除いたファイル名で保存する
        save_path = unique_path(upload_dir / Path(uploaded_file.name).name)
        save_path.write_bytes(uploaded_file.getvalue())

    return upload_dir


def unique_path(path: Path) -> Path:
    """同名のファイルが既にある場合に、連番を付けた別のパスを返す

    別々のフォルダにある同じ名前の図面を同時にアップロードしても、上書きされないようにする。

    Args:
        path: 保存したいパス

    Returns:
        Path: 存在しないパス（例: drawing.png → drawing_2.png）
    """
    candidate = path
    number = FIRST_DUPLICATE_NUMBER
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}_{number}{path.suffix}")
        number += 1
    return candidate


def _run_analysis(config: SystemConfig, uploaded_files: List[Any]) -> None:
    """アップロードされた図面を解析し、結果をセッションに保存する"""

    try:
        agent = create_agent_from_config(config)
        upload_dir = _save_uploads(config, uploaded_files)
        processor = create_batch_processor(config, str(upload_dir), str(upload_dir))

        progress_bar = st.progress(0.0)
        status_text = st.empty()
        status_text.text(f"解析を開始しています...（モデル: {agent.model}）")

        def update_progress(current: int, total: int, drawing_name: str) -> None:
            progress_bar.progress(current / total)
            status_text.text(f"解析済み: {current}/{total}（{drawing_name}）")

        results = processor.process_batch(agent, progress_callback=update_progress)
        statistics = processor.generate_statistics(results)

        st.session_state[SESSION_RESULTS] = sorted(
            (result for result in results if result is not None),
            key=lambda result: (result.drawing_path, result.page)
        )
        st.session_state[SESSION_ERRORS] = statistics['errors']
        st.session_state[SESSION_SKIPPED_PAGES] = statistics['skipped_pages']

        progress_bar.empty()
        status_text.empty()

        if statistics['successful_files']:
            st.success(f"{statistics['successful_files']}件の図面を解析しました。")

    except Exception as e:
        st.error(f"解析エラー: {e}")


def _show_errors(config: SystemConfig) -> None:
    """解析できなかった図面と、上限超過で解析しなかったページを表示"""

    skipped_pages = st.session_state.get(SESSION_SKIPPED_PAGES)
    if skipped_pages:
        st.warning(
            f"1ファイルあたりの上限（{config.get_max_pages_per_file()}ページ）を超えた"
            f"{skipped_pages}ページは解析していません。"
        )

    errors: List[Dict[str, Any]] = st.session_state.get(SESSION_ERRORS) or []
    if errors:
        with st.expander(f"⚠️ 解析できなかった図面（{len(errors)}件）", expanded=True):
            st.dataframe(
                pd.DataFrame([
                    {'図面名': Path(error['file']).name, 'エラー内容': error['error']}
                    for error in errors
                ]),
                width='stretch',
                hide_index=True
            )
