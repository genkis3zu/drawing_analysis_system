# src/ui/views/settings.py

import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

# プロジェクトルートをパスに追加
project_root = Path(__file__).parent.parent.parent.parent
sys.path.append(str(project_root))

from src.utils.config import API_KEY_ENV_VAR, API_KEY_PLACEHOLDER, DEFAULT_MODEL, RETIRED_MODELS
from src.utils.database import DatabaseManager
from src.ui.components import NotificationManager

def show():
    """設定ページを表示"""
    
    st.title("⚙️ 設定")
    st.markdown("抽出するフィールドやAPIなど、システムの各種設定を管理します。")
    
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
        key="extraction_fields_editor"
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
                NotificationManager.show_success("APIキーを更新しました")
                st.rerun()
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
                NotificationManager.show_success("API設定を保存しました")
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

def show_system_settings_tab():
    """システム設定タブ"""
    
    st.subheader("🖥️ システム設定")
    
    config = st.session_state.config
    if not config:
        st.error("設定ファイルが読み込まれていません")
        return
    
    # ファイル・ディレクトリ設定
    st.markdown("### 📁 ディレクトリ設定")
    
    directories = {
        "入力ディレクトリ": ("files.input_directory", "data/input/"),
        "出力ディレクトリ": ("files.output_directory", "data/output/"),
        "一時ディレクトリ": ("files.temp_directory", "data/temp/"),
        "エクセルテンプレート": ("excel.template_directory", "data/excel_templates/"),
        "エクセル出力": ("excel.output_directory", "data/excel_output/")
    }
    
    directory_values = {}
    
    for label, (config_key, default_value) in directories.items():
        current_value = config.get(config_key, default_value)
        new_value = st.text_input(f"{label}:", value=current_value, key=f"dir_{config_key}")
        directory_values[config_key] = new_value
        
        # ディレクトリ存在確認
        dir_path = Path(new_value)
        if dir_path.exists():
            st.success(f"✅ {label}: 存在")
        else:
            st.warning(f"⚠️ {label}: 存在しません")
            if st.button(f"📁 {label}作成", key=f"create_{config_key}"):
                try:
                    dir_path.mkdir(parents=True, exist_ok=True)
                    NotificationManager.show_success(f"{label}を作成しました")
                    st.rerun()
                except Exception as e:
                    NotificationManager.show_error(f"ディレクトリ作成エラー: {e}")
    
    # 処理設定
    st.markdown("### ⚡ 処理設定")
    
    col1, col2 = st.columns(2)
    
    with col1:
        batch_size = st.number_input(
            "バッチサイズ:",
            min_value=1,
            max_value=50,
            value=config.get('processing.batch_size', 10),
            help="同時に処理するファイル数"
        )
        
        max_workers = st.number_input(
            "最大ワーカー数:",
            min_value=1,
            max_value=16,
            value=config.get('processing.max_workers', 4),
            help="並列処理のワーカー数"
        )
    
    with col2:
        timeout_seconds = st.number_input(
            "タイムアウト（秒）:",
            min_value=30,
            max_value=1800,
            value=config.get('processing.timeout_seconds', 300),
            help="1ファイルあたりのタイムアウト時間"
        )
        
        retry_attempts = st.number_input(
            "リトライ回数:",
            min_value=0,
            max_value=10,
            value=config.get('processing.retry_attempts', 3),
            help="失敗時のリトライ回数"
        )
    
    # 画像処理設定
    st.markdown("### 🖼️ 画像処理設定")
    
    col1, col2 = st.columns(2)
    
    with col1:
        target_dpi = st.number_input(
            "目標DPI:",
            min_value=150,
            max_value=600,
            value=config.get('image_processing.target_dpi', 300),
            help="画像の目標解像度"
        )
        
        auto_enhance = st.checkbox(
            "自動画質向上",
            value=config.get('image_processing.auto_enhance', True),
            help="画像の自動補正を有効にする"
        )
    
    with col2:
        noise_reduction = st.checkbox(
            "ノイズ除去",
            value=config.get('image_processing.noise_reduction', True),
            help="画像のノイズ除去を有効にする"
        )
        
        contrast_adjustment = st.checkbox(
            "コントラスト調整",
            value=config.get('image_processing.contrast_adjustment', True),
            help="コントラストの自動調整を有効にする"
        )
    
    # システム設定保存
    if st.button("💾 システム設定保存", type="primary"):
        # ディレクトリ設定更新
        for config_key, new_value in directory_values.items():
            config.update(config_key, new_value)
        
        # 処理設定更新
        config.update('processing.batch_size', batch_size)
        config.update('processing.max_workers', max_workers)
        config.update('processing.timeout_seconds', timeout_seconds)
        config.update('processing.retry_attempts', retry_attempts)
        
        # 画像処理設定更新
        config.update('image_processing.target_dpi', target_dpi)
        config.update('image_processing.auto_enhance', auto_enhance)
        config.update('image_processing.noise_reduction', noise_reduction)
        config.update('image_processing.contrast_adjustment', contrast_adjustment)
        
        NotificationManager.show_success("システム設定を保存しました")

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
    
    # データベース操作
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("### 🔧 データベース操作")
        
        if st.button("🧹 データベース最適化", width='stretch'):
            optimize_database()
        
        if st.button("🔍 整合性チェック", width='stretch'):
            check_database_integrity()
        
        if st.button("📊 統計更新", width='stretch'):
            update_database_statistics()
    
    with col2:
        st.markdown("### 💾 バックアップ・復元")
        
        if st.button("💾 バックアップ作成", width='stretch'):
            create_database_backup()
        
        # バックアップファイル一覧
        show_backup_files()
    
    # データクリーンアップ
    st.markdown("### 🗑️ データクリーンアップ")
    
    col1, col2 = st.columns(2)
    
    with col1:
        cleanup_days = st.number_input(
            "古いデータの保持期間（日）:",
            min_value=1,
            max_value=365,
            value=30,
            help="この日数より古いデータを削除対象とします"
        )
    
    with col2:
        if st.button("🗑️ 古いデータ削除", width='stretch'):
            cleanup_old_data(cleanup_days)

def show_database_info():
    """データベース情報を表示"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if db_path:
            db_manager = DatabaseManager(db_path)
            db_info = db_manager.get_database_info()
        else:
            raise ValueError("データベースパスが設定されていません")
        
        # データベース基本情報
        col1, col2, col3 = st.columns(3)
        
        with col1:
            st.metric("データベースサイズ", f"{db_info.get('size_mb', 0):.2f} MB")
        
        with col2:
            total_records = sum(db_info.get('table_counts', {}).values())
            st.metric("総レコード数", f"{total_records:,}")
        
        with col3:
            db_status = "正常" if db_info.get('exists', False) else "エラー"
            st.metric("データベース状態", db_status)
        
        # テーブル別レコード数
        if 'table_counts' in db_info:
            st.markdown("### 📋 テーブル別レコード数")
            
            table_data = []
            for table, count in db_info['table_counts'].items():
                table_data.append({
                    'テーブル名': table,
                    'レコード数': f"{count:,}",
                    '割合': f"{count/total_records*100:.1f}%" if total_records > 0 else "0%"
                })
            
            df = pd.DataFrame(table_data)
            st.dataframe(df, width='stretch', hide_index=True)
    
    except Exception as e:
        st.error(f"データベース情報取得エラー: {e}")

def optimize_database():
    """データベース最適化"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if not db_path:
            NotificationManager.show_error("データベースパスが設定されていません")
            return
            
        with st.spinner("データベース最適化中..."):
            db_manager = DatabaseManager(db_path)
            db_manager.vacuum_database()
        
        NotificationManager.show_success("データベース最適化完了")
    
    except Exception as e:
        NotificationManager.show_error(f"データベース最適化エラー: {e}")

def check_database_integrity():
    """データベース整合性チェック"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if not db_path:
            NotificationManager.show_error("データベースパスが設定されていません")
            return
            
        with st.spinner("整合性チェック中..."):
            db_manager = DatabaseManager(db_path)
            is_ok = db_manager.check_integrity()
        
        if is_ok:
            NotificationManager.show_success("データベース整合性: 正常")
        else:
            NotificationManager.show_error("データベース整合性: 問題を検出")
    
    except Exception as e:
        NotificationManager.show_error(f"整合性チェックエラー: {e}")

def update_database_statistics():
    """データベース統計更新"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if not db_path:
            NotificationManager.show_error("データベースパスが設定されていません")
            return
            
        with st.spinner("統計情報更新中..."):
            db_manager = DatabaseManager(db_path)
            db_manager.update_statistics()
        
        NotificationManager.show_success("統計情報を更新しました")
    
    except Exception as e:
        NotificationManager.show_error(f"統計更新エラー: {e}")

def create_database_backup():
    """データベースバックアップ作成"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if not db_path:
            NotificationManager.show_error("データベースパスが設定されていません")
            return
            
        with st.spinner("バックアップ作成中..."):
            db_manager = DatabaseManager(db_path)
            backup_path = db_manager.backup_database()
        
        NotificationManager.show_success(f"バックアップ作成完了: {backup_path}")
    
    except Exception as e:
        NotificationManager.show_error(f"バックアップ作成エラー: {e}")

def show_backup_files():
    """バックアップファイル一覧を表示"""
    
    with st.expander("📁 バックアップファイル一覧", expanded=False):
        try:
            # バックアップディレクトリパス
            backup_dir_str = "database/backups"
            backup_dir = Path(backup_dir_str)
            
            if backup_dir.exists():
                backup_files = list(backup_dir.glob("*.db"))
                
                if backup_files:
                    backup_data = []
                    for file_path in sorted(backup_files, reverse=True):
                        stat = file_path.stat()
                        backup_data.append({
                            'ファイル名': file_path.name,
                            'サイズ': f"{stat.st_size / 1024 / 1024:.2f} MB",
                            '作成日時': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
                        })
                    
                    df = pd.DataFrame(backup_data)
                    st.dataframe(df, width='stretch', hide_index=True)
                else:
                    st.info("バックアップファイルがありません")
            else:
                st.info(f"バックアップディレクトリが存在しません: {backup_dir_str}")
                if st.button("バックアップディレクトリを作成"):
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    st.success(f"バックアップディレクトリを作成しました: {backup_dir_str}")
                    st.rerun()
        
        except Exception as e:
            st.error(f"バックアップファイル取得エラー: {e}")

def cleanup_old_data(days: int):
    """古いデータをクリーンアップ"""
    
    try:
        config = st.session_state.config
        db_path = config.get('database.path', 'database/drawing_analysis.db')
        
        if not db_path:
            NotificationManager.show_error("データベースパスが設定されていません")
            return
            
        with st.spinner(f"{days}日より古いデータを削除中..."):
            db_manager = DatabaseManager(db_path)
            deleted_count = db_manager.cleanup_old_data(days)
        
        NotificationManager.show_success(f"{deleted_count}件のデータを削除しました")
    
    except Exception as e:
        NotificationManager.show_error(f"データクリーンアップエラー: {e}")

# ログレベルの選択肢
LOG_LEVEL_OPTIONS = ["DEBUG", "INFO", "WARNING", "ERROR"]

# 1ファイルあたりの最大解析ページ数の入力上限
MAX_PAGES_LIMIT = 500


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
    
    # 詳細設定保存
    if st.button("💾 詳細設定保存", type="primary"):
        config.set('extraction.confidence_threshold', confidence_threshold)
        config.set('logging.level', log_level)
        config.set('files.max_pages_per_file', int(max_pages_per_file))
        config.save()
        
        NotificationManager.show_success("詳細設定を保存しました")
    
    # 設定ファイル管理
    st.markdown("### 📄 設定ファイル管理")
    
    col1, col2, col3 = st.columns(3)
    
    with col1:
        if st.button("📥 設定エクスポート", width='stretch'):
            export_settings()
    
    with col2:
        if st.button("📤 設定インポート", width='stretch'):
            show_import_settings()
    
    with col3:
        if st.button("🔄 設定リセット", width='stretch'):
            reset_settings()

def export_settings():
    """設定をエクスポート"""
    
    try:
        config = st.session_state.config
        
        # APIキーは除外してエクスポート
        export_config = config.config.copy()
        if 'openai' in export_config and 'api_key' in export_config['openai']:
            export_config['openai']['api_key'] = API_KEY_PLACEHOLDER
        
        import yaml
        config_yaml = yaml.dump(export_config, default_flow_style=False, allow_unicode=True)
        
        st.download_button(
            label="📥 設定ファイルダウンロード",
            data=config_yaml,
            file_name=f"config_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.yaml",
            mime="text/yaml"
        )
        
        NotificationManager.show_success("設定をエクスポートしました")
    
    except Exception as e:
        NotificationManager.show_error(f"設定エクスポートエラー: {e}")

def show_import_settings():
    """設定インポート画面を表示"""
    
    st.markdown("#### 📤 設定インポート")
    
    uploaded_config = st.file_uploader(
        "設定ファイル（YAML）をアップロード:",
        type=['yaml', 'yml'],
        help="エクスポートした設定ファイルをアップロード"
    )
    
    if uploaded_config:
        if st.button("⚠️ 設定を上書きインポート"):
            import_settings(uploaded_config)

def import_settings(uploaded_file):
    """設定をインポート"""
    
    try:
        import yaml
        
        # ファイル内容読み込み
        config_data = yaml.safe_load(uploaded_file.getvalue())
        
        # 現在の設定を更新
        config = st.session_state.config
        config.config.update(config_data)
        config.save()
        
        NotificationManager.show_success("設定をインポートしました。ページを再読み込みしてください。")
    
    except Exception as e:
        NotificationManager.show_error(f"設定インポートエラー: {e}")

def reset_settings():
    """設定をリセット"""
    
    st.markdown("#### ⚠️ 設定リセット")
