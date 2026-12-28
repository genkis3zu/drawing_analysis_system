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
            'backup_path': 'database/backups/'
        },
        'files': {
            'input_directory': 'data/input/',
            'output_directory': 'data/output/',
            # Web UIからアップロードされた図面の保存先（履歴から図面を見返すために保持する）
            'upload_directory': 'data/uploads/',
            'samples_directory': 'data/samples/',
            'supported_formats': ['.jpg', '.jpeg', '.png', '.pdf', '.tif', '.tiff'],
            # 複数ページのPDF・TIFFで解析する最大ページ数（1ページ = 1図面 = APIリクエスト1回）
            'max_pages_per_file': 50
        },
        'image_processing': {
            # AIへ送信する画像の長辺の上限（ピクセル）
            'max_upload_edge_px': 4096
        },
        'processing': {
            # 並列解析数（APIのレート制限に合わせて調整）
            'max_workers': 4,
            # 解析に失敗した図面を再試行する回数
            'retry_attempts': 3
        },
        'extraction': {
            'confidence_threshold': 0.7,
            'default_fields': [
                '図面番号', '部品番号', '製品名', '材質',
                '寸法', '表面処理', '精度', '重量'
            ],
            # 過去に人が修正した内容をプロンプトに含める件数（0で無効）
            'correction_examples': 5,
            # フィールド名 -> 抽出のヒント（書かれている場所や書式）
            'field_hints': {
                '図面番号': '表題欄の図番',
                '製品名': '表題欄の品名・名称',
                '寸法': '外形の主要寸法（例: 100×50×25、φ20×30）',
                '精度': '一般公差・公差等級の指示（例: JIS B 0405-m、±0.1）'
            }
        },
        'logging': {
            'level': 'INFO',
            'file': 'logs/drawing_analysis.log',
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

    def export_without_secrets(self) -> Dict[str, Any]:
        """APIキーを除いた設定のコピーを返す（設定ファイルのエクスポート用）

        Returns:
            Dict[str, Any]: APIキーをプレースホルダーに置き換えた設定。元の設定は変更しない
        """
        exported = copy.deepcopy(self.config)
        exported.setdefault('openai', {})['api_key'] = API_KEY_PLACEHOLDER
        return exported

    def import_settings(self, imported: Any) -> None:
        """エクスポートした設定を現在の設定に取り込んで保存する

        取り込む設定に含まれない項目は現在の値を保つ。APIキーは、取り込む設定に
        実際のキーが入っている場合だけ上書きする（プレースホルダーでは消さない）。

        Args:
            imported: 設定ファイルを読み込んだ内容

        Raises:
            ValueError: 設定の形式（セクション名 -> 設定の辞書）になっていない場合
        """
        if not isinstance(imported, dict) or not all(
            isinstance(section, dict) for section in imported.values()
        ):
            raise ValueError("設定ファイルの形式が正しくありません")

        imported = expand_env_vars(copy.deepcopy(imported))
        imported_key = imported.get('openai', {}).get('api_key')
        if not imported_key or imported_key == API_KEY_PLACEHOLDER:
            imported.get('openai', {}).pop('api_key', None)

        self.config = self._merge_configs(self.config, imported)
        self.save()

    def reset_to_defaults(self) -> None:
        """設定を初期値に戻して保存する（設定ファイルに保存されているAPIキーは保持する）"""
        api_key = self.get('openai.api_key')
        self.config = copy.deepcopy(self.DEFAULT_CONFIG)
        if api_key:
            self.config['openai']['api_key'] = api_key
        self.save()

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
            'files.upload_directory'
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

    def get_correction_example_limit(self) -> int:
        """プロンプトに含める過去の修正例の件数を取得（0で無効）"""
        return max(0, int(self.get(
            'extraction.correction_examples',
            self.DEFAULT_CONFIG['extraction']['correction_examples']
        )))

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
        defaults = self.DEFAULT_CONFIG['database']
        return {
            'path': self.get('database.path', defaults['path']),
            'backup_path': self.get('database.backup_path', defaults['backup_path'])
        }

    def get_processing_config(self) -> Dict[str, Any]:
        """処理設定を取得"""
        defaults = self.DEFAULT_CONFIG['processing']
        return {
            'max_workers': self.get('processing.max_workers', defaults['max_workers']),
            'retry_attempts': self.get('processing.retry_attempts', defaults['retry_attempts'])
        }

    def get_image_config(self) -> Dict[str, Any]:
        """画像処理設定を取得"""
        return {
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
