# src/ui/views/settings.py

import os
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

from src.ui.components import NotificationManager
from src.utils.config import API_KEY_ENV_VAR, DEFAULT_MODEL, RETIRED_MODELS
from src.utils.database import DatabaseManager


# 再描画後に表示するメッセージを保持するセッションのキー
FLASH_MESSAGE_KEY = "settings_flash_message"

# 設定の値を保持している入力欄のキー（設定を外から書き換えたときに作り直す）
FIELDS_EDITOR_KEY = "extraction_fields_editor"
DIRECTORY_INPUT_KEY_PREFIX = "dir_"


def reload_with_message(message: str) -> None:
    """設定の変更を画面全体（サイドバーや他のタブの入力欄）に反映して、結果を表示する

    入力欄が以前の値を持ち続けないよう、設定値を保持している入力欄の状態を消してから
    再描画する。

    Args:
        message: 再描画後に表示するメッセージ
    """
    for key in list(st.session_state.keys()):
        if key == FIELDS_EDITOR_KEY or str(key).startswith(DIRECTORY_INPUT_KEY_PREFIX):
            del st.session_state[key]

    st.session_state[FLASH_MESSAGE_KEY] = message
    st.rerun()


def show():
    """設定ページを表示"""

    st.title("⚙️ 設定")
    st.markdown("抽出するフィールドやAPIなど、システムの各種設定を管理します。")

    # 画面全体を再描画した後に、直前の操作の結果を表示する。
    # 表示領域は常に確保しておく（メッセージの有無で後続の要素の位置が変わると、
    # 次の操作のときに選択中のタブが先頭に戻ってしまうため）
    message_area = st.container()
    flash_message = st.session_state.pop(FLASH_MESSAGE_KEY, None)
    if flash_message:
        message_area.success(flash_message)

    # タブ構成
    tab_fields, tab1, tab2, tab3, tab4 = st.tabs(
        ["📝 抽出フィールド", "🔑 API設定", "🖥️ システム設定", "📊 データベース管理", "🔧 詳細設定"]
    )

    with tab_fields:
        show_extraction_fields_tab()

    with tab1:
        show_api_settings_tab()

    with tab2:
        show_system_settings_tab()

    with tab3:
        show_database_management_tab()

    with tab4:
        show_advanced_settings_tab()

# 抽出フィールド編集表の列名
FIELD_NAME_COLUMN = "フィールド名"
FIELD_HINT_COLUMN = "ヒント（書かれている場所・書式など。省略可）"

# 推論の深さの選択肢（先頭はモデルのデフォルト値を使う）
REASONING_EFFORT_DEFAULT_LABEL = "モデルのデフォルト"
REASONING_EFFORT_OPTIONS = [REASONING_EFFORT_DEFAULT_LABEL, "low", "medium", "high"]


def show_extraction_fields_tab():
    """抽出フィールド設定タブ"""

    st.subheader("📝 抽出フィールド")
    st.markdown(
        "図面から読み取る項目を定義します。ここに並べた順が、一覧表とExcelの列の順になります。"
        "ヒントには、表題欄のどこに書かれているかや書式の例を書くと精度が上がります。"
    )

    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    hints = config.get_field_hints()
    current_fields = pd.DataFrame(
        [
            {FIELD_NAME_COLUMN: name, FIELD_HINT_COLUMN: hints.get(name, "")}
            for name in config.get_extraction_fields()
        ],
        columns=[FIELD_NAME_COLUMN, FIELD_HINT_COLUMN]
    )

    edited_fields = st.data_editor(
        current_fields,
        num_rows="dynamic",
        width='stretch',
        hide_index=True,
        key=FIELDS_EDITOR_KEY
    )
    st.caption("行の追加は表の最下行から、削除は行を選択してDeleteキーで行えます。")

    if st.button("💾 抽出フィールドを保存", type="primary"):
        fields = {}
        for _, row in edited_fields.iterrows():
            name = str(row[FIELD_NAME_COLUMN] or "").strip() if pd.notna(row[FIELD_NAME_COLUMN]) else ""
            hint = str(row[FIELD_HINT_COLUMN] or "").strip() if pd.notna(row[FIELD_HINT_COLUMN]) else ""
            if name and name not in fields:
                fields[name] = hint

        config.set_extraction_fields(fields)
        config.save()
        NotificationManager.show_success(f"抽出フィールドを保存しました（{len(fields)}件）")


# 最大出力トークン数の入力範囲
MIN_OUTPUT_TOKENS = 500
MAX_OUTPUT_TOKENS = 128000
OUTPUT_TOKENS_STEP = 500

# 画像の解像度指定の選択肢
IMAGE_DETAIL_OPTIONS = ["high", "original", "auto", "low"]

# APIキー表示時に末尾から見せる文字数
API_KEY_VISIBLE_SUFFIX = 4


def show_api_settings_tab():
    """API設定タブ"""

    st.subheader("🔑 OpenAI API設定")

    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    col1, col2 = st.columns([2, 1])

    with col1:
        # APIキー設定
        st.markdown("### 🗝️ APIキー")

        current_api_key = config.get_api_key()

        # APIキー表示
        if current_api_key:
            source = f"環境変数 {API_KEY_ENV_VAR}" if os.environ.get(API_KEY_ENV_VAR) else "config.yaml"
            st.success(f"✅ APIキー設定済み（{source}）: ***{current_api_key[-API_KEY_VISIBLE_SUFFIX:]}")
        else:
            st.warning(f"⚠️ APIキーが設定されていません（環境変数 {API_KEY_ENV_VAR} でも設定できます）")

        # APIキー入力
        new_api_key = st.text_input(
            "新しいAPIキー:",
            type="password",
            help="OpenAI APIキーを入力してください（config.yaml に保存されます）",
            placeholder="sk-..."
        )

        if st.button("🔄 APIキー更新"):
            if new_api_key and new_api_key.strip():
                config.update('openai.api_key', new_api_key.strip())
                reload_with_message("APIキーを更新しました")
            else:
                NotificationManager.show_error("APIキーを入力してください")

        # モデル設定
        st.markdown("### 🤖 モデル設定")

        configured_model = config.get('openai.model') or DEFAULT_MODEL
        if configured_model in RETIRED_MODELS:
            st.warning(
                f"⚠️ 設定されているモデル `{configured_model}` は提供終了しています。"
                f"`{DEFAULT_MODEL}` で解析します。下の欄を更新して保存してください。"
            )

        selected_model = st.text_input(
            "使用モデル:",
            value=config.get_model(),
            help=f"画像入力に対応したOpenAIのモデルIDを入力（デフォルト: {DEFAULT_MODEL}）"
        )

        # パラメータ設定
        col_param1, col_param2 = st.columns(2)

        with col_param1:
            current_detail = config.get('openai.image_detail', IMAGE_DETAIL_OPTIONS[0])
            image_detail = st.selectbox(
                "画像の解像度指定:",
                IMAGE_DETAIL_OPTIONS,
                index=IMAGE_DETAIL_OPTIONS.index(current_detail) if current_detail in IMAGE_DETAIL_OPTIONS else 0,
                help="high: 高解像度で解析（推奨） / original: 元の解像度（対応モデルのみ） / low: 低コスト"
            )

        with col_param2:
            current_max_tokens = int(config.get('openai.max_tokens', MIN_OUTPUT_TOKENS))
            max_tokens = st.number_input(
                "最大出力トークン数:",
                min_value=MIN_OUTPUT_TOKENS,
                max_value=MAX_OUTPUT_TOKENS,
                value=min(max(current_max_tokens, MIN_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS),
                step=OUTPUT_TOKENS_STEP,
                help="推論トークンを含む出力の上限。小さすぎると結果が途中で打ち切られます"
            )

        current_effort = config.get('openai.reasoning_effort') or REASONING_EFFORT_DEFAULT_LABEL
        reasoning_effort = st.selectbox(
            "推論の深さ:",
            REASONING_EFFORT_OPTIONS,
            index=(
                REASONING_EFFORT_OPTIONS.index(current_effort)
                if current_effort in REASONING_EFFORT_OPTIONS else 0
            ),
            help="高くすると読み取りが慎重になりますが、時間とトークン消費が増えます"
        )

        # API設定保存
        if st.button("💾 API設定保存", type="primary"):
            if selected_model.strip():
                config.set('openai.model', selected_model.strip())
                config.set('openai.image_detail', image_detail)
                config.set('openai.max_tokens', int(max_tokens))
                config.set(
                    'openai.reasoning_effort',
                    None if reasoning_effort == REASONING_EFFORT_DEFAULT_LABEL else reasoning_effort
                )
                config.save()
                # サイドバーのモデル表示にも反映する
                reload_with_message("API設定を保存しました")
            else:
                NotificationManager.show_error("モデルIDを入力してください")

    with col2:
        # API接続テスト
        st.markdown("### 🔍 接続テスト")

        if st.button("🧪 API接続テスト", width='stretch'):
            test_api_connection()

        # API使用量情報
        st.markdown("### 📊 使用量情報")
        st.info("使用量と料金はOpenAIのダッシュボード（Usage）で確認してください")

        # APIキー管理のヒント
        with st.expander("💡 APIキー管理のコツ", expanded=False):
            st.markdown("""
            **セキュリティ:**
            - APIキーは他人と共有しない
            - 定期的にキーをローテーション
            - 使用量を定期的に監視

            **コスト管理:**
            - 使用制限を設定
            - 不要な処理は削減
            - バッチ処理で効率化
            """)

def test_api_connection():
    """API接続をテスト（設定中のモデルが利用できるかを確認する）"""

    try:
        config = st.session_state.config
        api_key = config.get_api_key()

        if not api_key:
            NotificationManager.show_error("APIキーが設定されていません")
            return

        model = config.get_model()
        with st.spinner("API接続をテスト中..."):
            import openai
            client = openai.OpenAI(api_key=api_key)

            # モデル情報の取得（トークンを消費しない）
            client.models.retrieve(model)

            NotificationManager.show_success(f"✅ API接続テスト成功（モデル: {model}）")

    except Exception as e:
        NotificationManager.show_error(f"❌ API接続テスト失敗: {str(e)}")

# ディレクトリ設定の表示名と設定キー
DIRECTORY_SETTINGS = {
    "フォルダ一括処理の入力ディレクトリ": "files.input_directory",
    "フォルダ一括処理の出力ディレクトリ": "files.output_directory",
    "アップロードした図面の保存先": "files.upload_directory"
}

# 処理設定の入力範囲
MAX_WORKERS_LIMIT = 16
MAX_RETRY_LIMIT = 10
MIN_UPLOAD_EDGE_PX = 1024
MAX_UPLOAD_EDGE_PX = 8192
UPLOAD_EDGE_STEP_PX = 512


def show_system_settings_tab():
    """システム設定タブ"""

    st.subheader("🖥️ システム設定")

    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    # ファイル・ディレクトリ設定
    st.markdown("### 📁 ディレクトリ設定")

    directory_values = {}

    for label, config_key in DIRECTORY_SETTINGS.items():
        current_value = config.get(config_key, "")
        new_value = st.text_input(
            f"{label}:", value=current_value, key=f"{DIRECTORY_INPUT_KEY_PREFIX}{config_key}"
        )
        directory_values[config_key] = new_value

        if not Path(new_value).exists():
            st.caption(f"⚠️ {label}はまだ存在しません（保存時または初回の利用時に作成されます）")

    # 処理設定
    st.markdown("### ⚡ 処理設定")

    processing_config = config.get_processing_config()
    col1, col2 = st.columns(2)

    with col1:
        max_workers = st.number_input(
            "並列解析数:",
            min_value=1,
            max_value=MAX_WORKERS_LIMIT,
            value=min(int(processing_config['max_workers']), MAX_WORKERS_LIMIT),
            help="同時に解析する図面の数。レート制限エラーが出る場合は下げてください"
        )

    with col2:
        retry_attempts = st.number_input(
            "リトライ回数:",
            min_value=0,
            max_value=MAX_RETRY_LIMIT,
            value=min(int(processing_config['retry_attempts']), MAX_RETRY_LIMIT),
            help="解析に失敗した図面を再試行する回数"
        )

    max_upload_edge_px = st.number_input(
        "AIへ送信する画像の長辺の上限（ピクセル）:",
        min_value=MIN_UPLOAD_EDGE_PX,
        max_value=MAX_UPLOAD_EDGE_PX,
        value=min(max(int(config.get_image_config()['max_upload_edge_px']), MIN_UPLOAD_EDGE_PX), MAX_UPLOAD_EDGE_PX),
        step=UPLOAD_EDGE_STEP_PX,
        help="大きいほど細かい文字を読み取りやすくなりますが、トークン消費が増えます"
    )

    # システム設定保存
    if st.button("💾 システム設定保存", type="primary"):
        try:
            for config_key, new_value in directory_values.items():
                Path(new_value).mkdir(parents=True, exist_ok=True)
                config.set(config_key, new_value)

            config.set('processing.max_workers', int(max_workers))
            config.set('processing.retry_attempts', int(retry_attempts))
            config.set('image_processing.max_upload_edge_px', int(max_upload_edge_px))
            config.save()

            NotificationManager.show_success("システム設定を保存しました")
        except OSError as e:
            NotificationManager.show_error(f"ディレクトリを作成できませんでした: {e}")


# 古いデータの保持期間（日）の入力範囲と初期値
MIN_RETENTION_DAYS = 1
MAX_RETENTION_DAYS = 3650
DEFAULT_RETENTION_DAYS = 365

BYTES_PER_MB = 1024 * 1024

# 古い解析履歴の削除を確認するチェックボックスのキー
CLEANUP_CONFIRM_KEY = "cleanup_confirmed"


def _create_database() -> DatabaseManager:
    """設定されているデータベースに接続する"""
    return DatabaseManager(st.session_state.config.get_database_config()['path'])


def _backup_directory() -> Path:
    """データベースのバックアップ先ディレクトリを返す"""
    return Path(st.session_state.config.get_database_config()['backup_path'])


def show_database_management_tab():
    """データベース管理タブ"""

    st.subheader("📊 データベース管理")

    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    # データベース情報表示
    show_database_info()

    st.markdown("---")

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("### 🔧 データベース操作")

        if st.button("🧹 データベース最適化", width='stretch'):
            optimize_database()

        if st.button("🔍 整合性チェック", width='stretch'):
            check_database_integrity()

    with col2:
        st.markdown("### 💾 バックアップ")

        if st.button("💾 バックアップ作成", width='stretch'):
            create_database_backup()

        show_backup_files()

    # データクリーンアップ
    st.markdown("### 🗑️ 古い解析履歴の削除")

    cleanup_days = st.number_input(
        "保持する期間（日）:",
        min_value=MIN_RETENTION_DAYS,
        max_value=MAX_RETENTION_DAYS,
        value=DEFAULT_RETENTION_DAYS,
        help="この日数より前に解析した履歴が削除の対象になります（アップロードした図面ファイルは削除されません）"
    )

    try:
        old_count = _create_database().count_old_data(int(cleanup_days))
    except Exception as e:
        st.error(f"解析履歴の件数を取得できませんでした: {e}")
        return

    if old_count == 0:
        st.caption(f"{int(cleanup_days)}日より前の解析履歴はありません。")
        return

    confirmed = st.checkbox(
        f"{int(cleanup_days)}日より前の解析履歴 {old_count}件を削除する（元に戻せません）",
        key=CLEANUP_CONFIRM_KEY
    )
    if st.button("🗑️ 古い解析履歴を削除", disabled=not confirmed):
        cleanup_old_data(int(cleanup_days))


def show_database_info():
    """データベース情報を表示"""

    try:
        db_info = _create_database().get_database_info()

        col1, col2, col3 = st.columns(3)
        col1.metric("データベースサイズ", f"{db_info.get('size_mb', 0):.2f} MB")
        col2.metric("解析履歴の件数", f"{db_info['table_counts']['analysis_results']:,}")
        col3.metric("データベース状態", "正常" if db_info.get('exists', False) else "エラー")

    except Exception as e:
        st.error(f"データベース情報取得エラー: {e}")


def optimize_database():
    """データベースを最適化（不要領域の解放と統計情報の更新）"""

    try:
        with st.spinner("データベースを最適化中..."):
            db_manager = _create_database()
            db_manager.vacuum_database()
            db_manager.update_statistics()

        NotificationManager.show_success("データベース最適化完了")

    except Exception as e:
        NotificationManager.show_error(f"データベース最適化エラー: {e}")


def check_database_integrity():
    """データベースの整合性をチェック"""

    try:
        with st.spinner("整合性をチェック中..."):
            is_ok = _create_database().check_integrity()

        if is_ok:
            NotificationManager.show_success("データベース整合性: 正常")
        else:
            NotificationManager.show_error("データベース整合性: エラーが検出されました")

    except Exception as e:
        NotificationManager.show_error(f"整合性チェックエラー: {e}")


def create_database_backup():
    """データベースのバックアップを作成"""

    try:
        with st.spinner("バックアップを作成中..."):
            backup_path = _create_database().backup_database(str(_backup_directory()))

        NotificationManager.show_success(f"バックアップ作成完了: {backup_path}")

    except Exception as e:
        NotificationManager.show_error(f"バックアップ作成エラー: {e}")


def show_backup_files():
    """バックアップファイル一覧を表示"""

    with st.expander("📁 バックアップファイル一覧", expanded=False):
        backup_dir = _backup_directory()
        backup_files = sorted(backup_dir.glob("*.db"), reverse=True) if backup_dir.is_dir() else []

        if not backup_files:
            st.info(f"バックアップファイルはまだありません（保存先: {backup_dir}）")
            return

        st.dataframe(
            pd.DataFrame([
                {
                    'ファイル名': file_path.name,
                    'サイズ': f"{file_path.stat().st_size / BYTES_PER_MB:.2f} MB",
                    '作成日時': datetime.fromtimestamp(file_path.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
                }
                for file_path in backup_files
            ]),
            width='stretch',
            hide_index=True
        )
        st.caption(f"保存先: {backup_dir}")


def cleanup_old_data(days: int):
    """古い解析履歴を削除"""

    try:
        with st.spinner(f"{days}日より前の解析履歴を削除中..."):
            deleted_count = _create_database().cleanup_old_data(days)
    except Exception as e:
        NotificationManager.show_error(f"データクリーンアップエラー: {e}")
        return

    # 件数の表示と確認のチェックを最新の状態に戻す
    st.session_state.pop(CLEANUP_CONFIRM_KEY, None)
    reload_with_message(f"{deleted_count}件の解析履歴を削除しました")


# ログレベルの選択肢
LOG_LEVEL_OPTIONS = ["DEBUG", "INFO", "WARNING", "ERROR"]

# 1ファイルあたりの最大解析ページ数の入力上限
MAX_PAGES_LIMIT = 500

# 解析に反映する修正例の件数の入力上限
MAX_CORRECTION_EXAMPLES = 30


def show_advanced_settings_tab():
    """詳細設定タブ"""

    st.subheader("🔧 詳細設定")

    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return

    col1, col2 = st.columns(2)

    with col1:
        confidence_threshold = st.slider(
            "信頼度閾値:",
            min_value=0.0,
            max_value=1.0,
            value=float(config.get('extraction.confidence_threshold', 0.7)),
            step=0.05,
            help="これ未満の信頼度のフィールドを「要確認」として表示・色付けします"
        )

        log_level = st.selectbox(
            "ログレベル:",
            LOG_LEVEL_OPTIONS,
            index=(
                LOG_LEVEL_OPTIONS.index(config.get('logging.level'))
                if config.get('logging.level') in LOG_LEVEL_OPTIONS else LOG_LEVEL_OPTIONS.index("INFO")
            ),
            help="出力するログのレベル（次回起動時から反映）"
        )

    with col2:
        max_pages_per_file = st.number_input(
            "1ファイルあたりの最大解析ページ数:",
            min_value=1,
            max_value=MAX_PAGES_LIMIT,
            value=min(config.get_max_pages_per_file(), MAX_PAGES_LIMIT),
            help="複数ページのPDF・TIFFは1ページごとにAPIを呼び出します。想定外の課金を防ぐための上限です"
        )

        correction_examples = st.number_input(
            "解析に反映する過去の修正例の件数:",
            min_value=0,
            max_value=MAX_CORRECTION_EXAMPLES,
            value=min(config.get_correction_example_limit(), MAX_CORRECTION_EXAMPLES),
            help="人が修正した内容（読み間違いの例）を次回以降の解析時にAIへ伝えます。0で無効"
        )

    # 詳細設定保存
    if st.button("💾 詳細設定保存", type="primary"):
        config.set('extraction.confidence_threshold', confidence_threshold)
        config.set('logging.level', log_level)
        config.set('files.max_pages_per_file', int(max_pages_per_file))
        config.set('extraction.correction_examples', int(correction_examples))
        config.save()

        NotificationManager.show_success("詳細設定を保存しました")

    # 設定ファイル管理
    st.markdown("### 📄 設定ファイル管理")
    show_settings_file_management(config)


def show_settings_file_management(config) -> None:
    """設定のエクスポート・インポート・リセットを表示"""

    st.download_button(
        label="📥 設定をエクスポート（APIキーは含みません）",
        data=yaml.dump(config.export_without_secrets(), default_flow_style=False, allow_unicode=True),
        file_name=f"config_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.yaml",
        mime="text/yaml"
    )

    with st.expander("📤 設定をインポート", expanded=False):
        uploaded_config = st.file_uploader(
            "エクスポートした設定ファイル（YAML）:",
            type=['yaml', 'yml'],
            help="ファイルに含まれる項目だけを上書きします。APIキーは現在の値を保ちます"
        )

        if st.button("📤 この設定を取り込む", disabled=uploaded_config is None):
            try:
                config.import_settings(yaml.safe_load(uploaded_config.getvalue()))
            except (ValueError, yaml.YAMLError) as e:
                NotificationManager.show_error(f"設定インポートエラー: {e}")
            else:
                reload_with_message("設定をインポートしました")

    with st.expander("🔄 設定を初期値に戻す", expanded=False):
        st.caption("抽出フィールドを含むすべての設定を初期値に戻します。設定ファイルに保存したAPIキーは保持されます。")
        confirmed = st.checkbox("すべての設定を初期値に戻す（元に戻せません）")

        if st.button("🔄 設定をリセット", disabled=not confirmed):
            config.reset_to_defaults()
            reload_with_message("設定を初期値に戻しました")
