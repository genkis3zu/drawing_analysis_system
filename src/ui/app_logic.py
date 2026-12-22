# src/ui/app_logic.py

"""Web UIの状態管理とファイル操作のロジック（Streamlitの画面描画から独立した部分）"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st


class UIState:
    """UIの状態管理クラス"""
    
    def __init__(self):
        self.current_result: Optional[Any] = None
        self.upload_history: List[str] = []
        self.is_processing: bool = False
    
    def set_current_result(self, result: Any) -> None:
        """現在の解析結果を設定"""
        self.current_result = result
    
    def set_processing_status(self, status: bool) -> None:
        """処理状態を設定"""
        self.is_processing = status
    
    def add_to_history(self, filename: str) -> None:
        """アップロード履歴に追加"""
        self.upload_history.append(filename)


class SessionManager:
    """セッション管理クラス"""
    
    def save_session_data(self, key: str, data: Any) -> None:
        """セッションデータを保存"""
        if hasattr(st, 'session_state'):
            st.session_state[key] = data
    
    def load_session_data(self, key: str) -> Any:
        """セッションデータを読み込み"""
        if hasattr(st, 'session_state') and key in st.session_state:
            return st.session_state[key]
        return None
    
    def initialize_session(self) -> None:
        """セッションを初期化"""
        if hasattr(st, 'session_state'):
            if 'ui_state' not in st.session_state:
                st.session_state.ui_state = UIState()


class StreamlitApp:
    """Streamlitアプリケーションのメインクラス（テスト用）"""
    
    def __init__(self, config: Dict[str, Any]):
        """初期化
        
        Args:
            config: アプリケーション設定
        """
        self.upload_dir = Path(config["upload_dir"])
        self.output_dir = Path(config["output_dir"])
        self.max_file_size_mb = config.get("max_file_size_mb", 10)
        self.allowed_extensions = config.get("allowed_extensions", [".png", ".jpg", ".jpeg"])
        self.auto_save = config.get("auto_save", True)
        
        # ディレクトリ作成
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # 状態管理
        self.session_manager = SessionManager()
        self.analysis_history: List[Any] = []
        
        # ログ設定
        self.logger = logging.getLogger(__name__)
    
    def validate_uploaded_file(self, uploaded_file) -> Tuple[bool, str]:
        """アップロードファイルの検証
        
        Args:
            uploaded_file: StreamlitのUploadedFileオブジェクト
            
        Returns:
            Tuple[bool, str]: (有効かどうか, メッセージ)
        """
        # 拡張子チェック
        file_extension = Path(uploaded_file.name).suffix.lower()
        if file_extension not in self.allowed_extensions:
            return False, f"サポートされていない拡張子です: {file_extension}"
        
        # サイズチェック
        if uploaded_file.size > self.max_file_size_mb * 1024 * 1024:
            return False, f"ファイルサイズが制限を超えています: {uploaded_file.size / (1024*1024):.1f}MB > {self.max_file_size_mb}MB"
        
        return True, "有効なファイルです"
    
    def analyze_drawing(self, uploaded_file, agent) -> Any:
        """図面解析を実行
        
        Args:
            uploaded_file: アップロードされたファイル
            agent: 解析エージェント
            
        Returns:
            解析結果
        """
        # ファイルを一時保存
        temp_path = self.upload_dir / uploaded_file.name
        with open(temp_path, 'wb') as f:
            f.write(uploaded_file.getvalue())
        
        try:
            # 解析実行
            result = agent.analyze_drawing(str(temp_path))
            
            # 履歴に追加
            if self.auto_save:
                self.add_to_history(result)
            
            return result
            
        finally:
            # 一時ファイル削除
            if temp_path.exists():
                temp_path.unlink()
    
    def update_analysis_result(self, result: Any, field_name: str, new_value: str) -> Any:
        """解析結果の更新
        
        Args:
            result: 解析結果
            field_name: フィールド名
            new_value: 新しい値
            
        Returns:
            更新された解析結果
        """
        result.update_field(field_name, new_value, "手動修正")
        return result
    
    def export_to_excel(self, result: Any) -> Path:
        """Excelに出力
        
        Args:
            result: 解析結果
            
        Returns:
            Path: 出力ファイルパス
        """
        from ..utils.excel_manager import ExcelManager
        
        excel_config = {
            "output_dir": str(self.output_dir),
            "template_dir": str(self.output_dir / "templates")
        }
        excel_manager = ExcelManager(excel_config)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"analysis_report_{timestamp}.xlsx"
        
        return excel_manager.export_single_result(result, output_file)
    
    def validate_a4_image(self, image_data: bytes) -> Tuple[bool, str]:
        """A4画像の検証
        
        Args:
            image_data: 画像データ
            
        Returns:
            Tuple[bool, str]: (A4かどうか, メッセージ)
        """
        try:
            return self._check_a4_dimensions(image_data)
        except Exception as e:
            return False, f"画像検証エラー: {e}"
    
    def _check_a4_dimensions(self, image_data: bytes) -> Tuple[bool, str]:
        """A4寸法のチェック（実装はモック用）"""
        # 実際の実装では画像のサイズと解像度をチェック
        return True, "有効なA4サイズです"
    
    def run_batch_processing(self, input_dir: str, agent) -> Optional[Path]:
        """バッチ処理の実行
        
        Args:
            input_dir: 入力ディレクトリ
            agent: 解析エージェント
            
        Returns:
            Optional[Path]: 結果ファイルパス
        """
        from ..utils.batch_processor import BatchProcessor
        
        config = {
            "input_dir": input_dir,
            "output_dir": str(self.output_dir),
            "max_workers": 2
        }
        
        processor = BatchProcessor(config)
        results = processor.process_batch(agent)
        
        if results:
            return processor.save_results(results)
        
        return None
    
    def add_to_history(self, result: Any) -> None:
        """履歴に追加"""
        self.analysis_history.append(result)
    
    def get_analysis_history(self) -> List[Any]:
        """解析履歴を取得"""
        return self.analysis_history
    
    def save_settings(self, settings: Dict[str, Any]) -> None:
        """設定を保存"""
        settings_file = self.output_dir / "app_settings.json"
        with open(settings_file, 'w', encoding='utf-8') as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    
    def load_settings(self) -> Dict[str, Any]:
        """設定を読み込み"""
        settings_file = self.output_dir / "app_settings.json"
        
        if settings_file.exists():
            with open(settings_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        
        # デフォルト設定
        return {
            "confidence_threshold": 0.7,
            "auto_save": True,
            "default_template": "basic"
        }
    
    def update_progress(self, current: int, total: int, message: str) -> None:
        """プログレスバーの更新（Streamlit環境でのみ動作）"""
        if hasattr(st, 'progress'):
            progress_bar = st.progress(0)
            progress_bar.progress(current / total)
            if hasattr(st, 'text'):
                st.text(message)
    
    def compare_results(self, result1: Any, result2: Any) -> Dict[str, Any]:
        """解析結果の比較"""
        from ..models.analysis_result import AnalysisComparison
        
        comparison = AnalysisComparison(result1, result2)
        return comparison.to_dict()
    
    def apply_template(self, result: Any, template_path: str) -> Path:
        """テンプレートを適用"""
        return self._apply_excel_template(result, template_path)
    
    def _apply_excel_template(self, result: Any, template_path: str) -> Path:
        """Excelテンプレートを適用（実装はモック用）"""
        from ..utils.excel_manager import ExcelManager
        
        excel_config = {
            "output_dir": str(self.output_dir),
            "template_dir": str(Path(template_path).parent)
        }
        excel_manager = ExcelManager(excel_config)
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"template_result_{timestamp}.xlsx"
        
        return excel_manager.export_with_template(result, Path(template_path), output_file)
