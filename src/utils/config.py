# src/utils/config.py

import copy
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

# APIキー未設定を表すプレースホルダー
API_KEY_PLACEHOLDER = 'your-openai-api-key-here'

# APIキーを読み込む環境変数名（config.yaml より優先される）
API_KEY_ENV_VAR = 'OPENAI_API_KEY'

# 設定ファイルのパスを指定する環境変数名（未指定時は DEFAULT_CONFIG_PATH）
CONFIG_PATH_ENV_VAR = 'DRAWING_ANALYSIS_CONFIG'
DEFAULT_CONFIG_PATH = 'config.yaml'

# デフォルトの解析モデル（画像入力対応モデル）
DEFAULT_MODEL = 'gpt-5.5'

# OpenAI側で提供終了となり、指定するとAPIエラーになるモデル
RETIRED_MODELS = frozenset({
    'gpt-4-vision-preview',
    'gpt-4-1106-vision-preview',
})

# "${VAR}" / "${VAR:-default}" 形式の環境変数参照
_ENV_VAR_PATTERN = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}')


def expand_env_vars(value: Any) -> Any:
    """設定値に含まれる環境変数参照を展開する

    Args:
        value: 設定値（辞書・リスト・文字列・その他）

    Returns:
        Any: "${VAR}" と "${VAR:-default}" を展開した設定値
    """
    if isinstance(value, dict):
        return {key: expand_env_vars(item) for key, item in value.items()}
    if isinstance(value, list):
        return [expand_env_vars(item) for item in value]
    if isinstance(value, str):
        return _ENV_VAR_PATTERN.sub(
            lambda match: os.environ.get(match.group(1), match.group(2) or ''),
            value
        )
    return value


class SystemConfig:
    """システム設定管理クラス"""
    
    DEFAULT_CONFIG = {
        'openai': {
            'api_key': API_KEY_PLACEHOLDER,
            'model': DEFAULT_MODEL,
            # 出力トークン上限（推論トークンを含むため余裕を持たせる）
            'max_tokens': 8000,
            # None の場合はモデルのデフォルト値を使う（推論モデルは変更不可）
            'temperature': None,
            # 画像の解像度指定: low / high / auto / original
            'image_detail': 'high',
            'timeout_seconds': 300,
            # 推論の深さ（low / medium / high など）。None の場合はモデルのデフォルト値
            'reasoning_effort': None,
            # JSONスキーマに準拠した応答（Structured Outputs）を使う
            'structured_output': True
        },
        'database': {
            'path': 'database/drawing_analysis.db',
            'backup_path': 'database/backups/',
            'auto_backup': True,
            'backup_interval_hours': 24
        },
        'files': {
            'input_directory': 'data/input/',
            'output_directory': 'data/output/',
            'temp_directory': 'data/temp/',
            # Web UIからアップロードされた図面の保存先（履歴から図面を見返すために保持する）
            'upload_directory': 'data/uploads/',
            'samples_directory': 'data/samples/',
            'supported_formats': ['.jpg', '.jpeg', '.png', '.pdf', '.tif', '.tiff'],
            # 複数ページのPDF・TIFFで解析する最大ページ数（1ページ = 1図面 = APIリクエスト1回）
            'max_pages_per_file': 50
        },
        'image_processing': {
            'target_dpi': 300,
            'min_dpi': 150,
            'max_dpi': 600,
            'auto_enhance': True,
            'noise_reduction': True,
            'contrast_adjustment': True,
            # AIへ送信する画像の長辺の上限（ピクセル）
            'max_upload_edge_px': 4096
        },
        'processing': {
            'batch_size': 10,
            'max_workers': 4,
            'timeout_seconds': 300,
            'retry_attempts': 3
        },
        'extraction': {
            'confidence_threshold': 0.7,
            'auto_correction': True,
            'default_fields': [
                '図面番号', '部品番号', '製品名', '材質',
                '寸法', '表面処理', '精度', '重量'
            ],
            # フィールド名 -> 抽出のヒント（書かれている場所や書式）
            'field_hints': {
                '図面番号': '表題欄の図番',
                '製品名': '表題欄の品名・名称',
                '寸法': '外形の主要寸法（例: 100×50×25、φ20×30）',
                '精度': '一般公差・公差等級の指示（例: JIS B 0405-m、±0.1）'
            }
        },
        'excel': {
            'template_directory': 'data/excel_templates/',
            'output_directory': 'data/excel_output/',
            'default_template': 'default_template.xlsx'
        },
        'learning': {
            'auto_learning': True,
            'confidence_threshold': 0.8,
            'similarity_threshold': 0.85,
            'min_training_samples': 5,
            'template_creation_threshold': 0.9
        },
        'ui': {
            'page_title': 'A4図面解析システム',
            'theme': 'light',
            'sidebar_state': 'expanded',
            'show_tips': True
        },
        'logging': {
            'level': 'INFO',
            'file': 'logs/drawing_analysis.log',
            'max_size_mb': 100,
            'backup_count': 5,
            'format': '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        }
    }
    
    def __init__(self, config_path: Optional[str] = None):
        """初期化
        
        Args:
            config_path: 設定ファイルのパス。None の場合は環境変数
                DRAWING_ANALYSIS_CONFIG、それもなければ config.yaml を使用
        """
        self.config_path = Path(
            config_path or os.environ.get(CONFIG_PATH_ENV_VAR) or DEFAULT_CONFIG_PATH
        )
        self.logger = logging.getLogger(__name__)
        self.config = self._load_config()
    
    def _load_config(self) -> Dict[str, Any]:
        """設定ファイルを読み込み"""
        if not self.config_path.exists():
            self.logger.info(f"設定ファイルが見つかりません。デフォルト設定を作成します: {self.config_path}")
            self._create_default_config()
            return copy.deepcopy(self.DEFAULT_CONFIG)
        
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f) or {}
            
            # 環境変数参照を展開してからデフォルト設定とマージ
            merged_config = self._merge_configs(self.DEFAULT_CONFIG, expand_env_vars(config))
            return merged_config
            
        except Exception as e:
            self.logger.error(f"設定ファイル読み込みエラー: {e}")
            self.logger.info("デフォルト設定を使用します")
            return copy.deepcopy(self.DEFAULT_CONFIG)
    
    def _merge_configs(self, default: Dict, user: Dict) -> Dict:
        """設定をマージ"""
        result = copy.deepcopy(default)
        
        for key, value in user.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._merge_configs(result[key], value)
            else:
                result[key] = value
        
        return result
    
    def _create_default_config(self):
        """デフォルト設定ファイルを作成"""
        try:
            # ディレクトリ作成
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            
            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.dump(self.DEFAULT_CONFIG, f, default_flow_style=False, 
                         allow_unicode=True, indent=2)
            
            self.logger.info(f"デフォルト設定ファイルを作成しました: {self.config_path}")
            
        except Exception as e:
            self.logger.error(f"設定ファイル作成エラー: {e}")
    
    def get(self, key_path: str, default: Any = None) -> Any:
        """設定値を取得（ドット記法対応）"""
        keys = key_path.split('.')
        value = self.config
        
        try:
            for key in keys:
                if isinstance(value, dict) and key in value:
                    value = value[key]
                else:
                    return default
            return value
        except Exception:
            return default
    
    def set(self, key_path: str, value: Any):
        """設定値を設定"""
        keys = key_path.split('.')
        config_ref = self.config
        
        # 最後のキー以外まで辿る
        for key in keys[:-1]:
            if key not in config_ref:
                config_ref[key] = {}
            config_ref = config_ref[key]
        
        # 値を設定
        config_ref[keys[-1]] = value
    
    def update(self, key_path: str, value: Any):
        """設定値を更新して保存"""
        self.set(key_path, value)
        self.save()
    
    def save(self):
        """設定ファイルを保存"""
        try:
            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.dump(self.config, f, default_flow_style=False,
                         allow_unicode=True, indent=2)
            self.logger.info("設定ファイルを保存しました")
        except Exception as e:
            self.logger.error(f"設定ファイル保存エラー: {e}")
    
    def validate(self) -> bool:
        """設定の妥当性をチェック"""
        errors = []
        
        # OpenAI APIキーチェック
        if not self.is_api_key_configured():
            errors.append(
                f"OpenAI APIキーが設定されていません（環境変数 {API_KEY_ENV_VAR} または config.yaml）"
            )
        
        # ディレクトリの存在チェック
        directories = [
            'files.input_directory',
            'files.output_directory', 
            'files.temp_directory'
        ]
        
        for dir_key in directories:
            dir_path = Path(self.get(dir_key, ''))
            if not dir_path.exists():
                try:
                    dir_path.mkdir(parents=True, exist_ok=True)
                    self.logger.info(f"ディレクトリを作成しました: {dir_path}")
                except Exception as e:
                    errors.append(f"ディレクトリ作成失敗 {dir_path}: {e}")
        
        # 数値範囲チェック
        confidence_threshold = self.get('extraction.confidence_threshold', 0.7)
        if not 0.0 <= confidence_threshold <= 1.0:
            errors.append("confidence_thresholdは0.0-1.0の範囲で設定してください")
        
        if errors:
            for error in errors:
                self.logger.error(f"設定エラー: {error}")
            return False
        
        return True
    
    def get_api_key(self) -> Optional[str]:
        """OpenAI APIキーを取得する

        環境変数 OPENAI_API_KEY を優先し、なければ config.yaml の値を使う。

        Returns:
            Optional[str]: APIキー。未設定の場合は None
        """
        api_key = os.environ.get(API_KEY_ENV_VAR) or self.get('openai.api_key')
        if not api_key or api_key == API_KEY_PLACEHOLDER:
            return None
        return api_key
    
    def is_api_key_configured(self) -> bool:
        """OpenAI APIキーが設定済みかどうか"""
        return self.get_api_key() is not None
    
    def get_model(self) -> str:
        """解析に使用するモデル名を取得する

        提供終了モデルが設定されている場合は、警告を出してデフォルトモデルに置き換える。

        Returns:
            str: モデル名
        """
        model = self.get('openai.model') or DEFAULT_MODEL
        if model in RETIRED_MODELS:
            self.logger.warning(
                f"モデル {model} は提供終了しています。{DEFAULT_MODEL} を使用します。"
                "config.yaml の openai.model を更新してください。"
            )
            return DEFAULT_MODEL
        return model
    
    def get_openai_config(self) -> Dict[str, Any]:
        """OpenAI設定を取得"""
        defaults = self.DEFAULT_CONFIG['openai']
        return {
            'api_key': self.get_api_key(),
            'model': self.get_model(),
            'max_tokens': self.get('openai.max_tokens', defaults['max_tokens']),
            'temperature': self.get('openai.temperature', defaults['temperature']),
            'image_detail': self.get('openai.image_detail', defaults['image_detail']),
            'timeout_seconds': self.get('openai.timeout_seconds', defaults['timeout_seconds']),
            'reasoning_effort': self.get('openai.reasoning_effort') or None,
            'structured_output': bool(
                self.get('openai.structured_output', defaults['structured_output'])
            )
        }
    
    def get_extraction_fields(self) -> List[str]:
        """抽出対象のフィールド名を取得（空白と重複を除く）"""
        fields: List[str] = []
        for name in self.get('extraction.default_fields') or []:
            name = str(name).strip()
            if name and name not in fields:
                fields.append(name)
        return fields
    
    def get_field_hints(self) -> Dict[str, str]:
        """抽出対象フィールドのヒントを取得（ヒントが空のものは除く）"""
        hints = self.get('extraction.field_hints') or {}
        fields = self.get_extraction_fields()
        return {
            name: str(hints[name]).strip()
            for name in fields
            if hints.get(name) and str(hints[name]).strip()
        }
    
    def set_extraction_fields(self, fields: Dict[str, str]) -> None:
        """抽出対象フィールドとヒントをまとめて設定する（保存は save() で行う）
        
        Args:
            fields: フィールド名 -> ヒント（ヒントなしは空文字）。順序がそのまま抽出順になる
        """
        names = [name.strip() for name in fields if name and name.strip()]
        self.set('extraction.default_fields', names)
        self.set('extraction.field_hints', {
            name.strip(): hint.strip()
            for name, hint in fields.items()
            if name and name.strip() and hint and hint.strip()
        })
    
    def get_max_pages_per_file(self) -> int:
        """1ファイルあたりの最大解析ページ数を取得"""
        return int(self.get(
            'files.max_pages_per_file',
            self.DEFAULT_CONFIG['files']['max_pages_per_file']
        ))
    
    def get_supported_formats(self) -> List[str]:
        """対応ファイル形式（拡張子）を取得"""
        return list(self.get(
            'files.supported_formats',
            self.DEFAULT_CONFIG['files']['supported_formats']
        ))
    
    def get_database_config(self) -> Dict[str, Any]:
        """データベース設定を取得"""
        return {
            'path': self.get('database.path', 'database/drawing_analysis.db'),
            'backup_path': self.get('database.backup_path', 'database/backups/'),
            'auto_backup': self.get('database.auto_backup', True),
            'backup_interval_hours': self.get('database.backup_interval_hours', 24)
        }
    
    def get_processing_config(self) -> Dict[str, Any]:
        """処理設定を取得"""
        return {
            'batch_size': self.get('processing.batch_size', 10),
            'max_workers': self.get('processing.max_workers', 4),
            'timeout_seconds': self.get('processing.timeout_seconds', 300),
            'retry_attempts': self.get('processing.retry_attempts', 3)
        }
    
    def get_image_config(self) -> Dict[str, Any]:
        """画像処理設定を取得"""
        return {
            'target_dpi': self.get('image_processing.target_dpi', 300),
            'min_dpi': self.get('image_processing.min_dpi', 150),
            'max_dpi': self.get('image_processing.max_dpi', 600),
            'auto_enhance': self.get('image_processing.auto_enhance', True),
            'noise_reduction': self.get('image_processing.noise_reduction', True),
            'contrast_adjustment': self.get('image_processing.contrast_adjustment', True),
            'max_upload_edge_px': self.get(
                'image_processing.max_upload_edge_px',
                self.DEFAULT_CONFIG['image_processing']['max_upload_edge_px']
            )
        }
    
    def __str__(self) -> str:
        """設定の文字列表現"""
        return f"SystemConfig(config_path={self.config_path})"
    
    def __repr__(self) -> str:
        return self.__str__()
