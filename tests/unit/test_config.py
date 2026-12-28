"""SystemConfigのユニットテスト"""

import pytest

from src.utils.config import (
    API_KEY_ENV_VAR,
    API_KEY_PLACEHOLDER,
    CONFIG_PATH_ENV_VAR,
    DEFAULT_MODEL,
    RETIRED_MODELS,
    SystemConfig,
    expand_env_vars,
)

TEST_ENV_VAR = "DRAWING_ANALYSIS_TEST_VALUE"


class TestExpandEnvVars:
    """環境変数展開のテストクラス"""

    def test_設定済みの環境変数を展開(self, monkeypatch):
        """${VAR} と ${VAR:-default} が環境変数の値に展開されることをテスト"""
        # Given
        monkeypatch.setenv(TEST_ENV_VAR, "from-env")

        # When/Then
        assert expand_env_vars(f"${{{TEST_ENV_VAR}}}") == "from-env"
        assert expand_env_vars(f"${{{TEST_ENV_VAR}:-fallback}}") == "from-env"

    def test_未設定の環境変数はデフォルト値(self, monkeypatch):
        """未設定の場合はデフォルト値（なければ空文字）になることをテスト"""
        # Given
        monkeypatch.delenv(TEST_ENV_VAR, raising=False)

        # When/Then
        assert expand_env_vars(f"${{{TEST_ENV_VAR}:-data/input/}}") == "data/input/"
        assert expand_env_vars(f"${{{TEST_ENV_VAR}}}") == ""

    def test_辞書とリストの中も展開(self, monkeypatch):
        """入れ子の設定値も展開し、文字列以外はそのまま返すことをテスト"""
        # Given
        monkeypatch.setenv(TEST_ENV_VAR, "value")
        config = {"a": {"b": f"${{{TEST_ENV_VAR}}}"}, "c": [f"x-${{{TEST_ENV_VAR}}}", 3], "d": True}

        # When
        expanded = expand_env_vars(config)

        # Then
        assert expanded == {"a": {"b": "value"}, "c": ["x-value", 3], "d": True}


class TestSystemConfig:
    """SystemConfigのテストクラス"""

    @pytest.fixture(autouse=True)
    def clear_env(self, monkeypatch):
        """実行環境の環境変数の影響を受けないようにする"""
        monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
        monkeypatch.delenv(CONFIG_PATH_ENV_VAR, raising=False)

    @pytest.fixture
    def write_config(self, tmp_path):
        """設定ファイルを作成して SystemConfig を返すファクトリ"""
        def factory(content: str) -> SystemConfig:
            config_path = tmp_path / "config.yaml"
            config_path.write_text(content, encoding="utf-8")
            return SystemConfig(str(config_path))
        return factory

    def test_設定ファイルがなければデフォルト設定で作成(self, tmp_path):
        """設定ファイルがない場合はデフォルト設定で作成されることをテスト"""
        # Given
        config_path = tmp_path / "config.yaml"

        # When
        config = SystemConfig(str(config_path))

        # Then
        assert config_path.exists()
        assert config.get_model() == DEFAULT_MODEL
        assert config.is_api_key_configured() is False

    def test_環境変数で設定ファイルのパスを指定(self, tmp_path, monkeypatch):
        """パス未指定時は環境変数の設定ファイルを読むことをテスト"""
        # Given
        config_path = tmp_path / "custom.yaml"
        config_path.write_text('openai:\n  model: "custom-model"\n', encoding="utf-8")
        monkeypatch.setenv(CONFIG_PATH_ENV_VAR, str(config_path))

        # When
        config = SystemConfig()

        # Then
        assert config.get_model() == "custom-model"

    def test_ユーザー設定とデフォルト設定をマージ(self, write_config):
        """指定した値だけが上書きされ、他はデフォルト値になることをテスト"""
        # Given
        retry_attempts = 7
        config = write_config(f"processing:\n  retry_attempts: {retry_attempts}\n")

        # When
        processing_config = config.get_processing_config()

        # Then
        assert processing_config["retry_attempts"] == retry_attempts
        assert processing_config["max_workers"] == SystemConfig.DEFAULT_CONFIG["processing"]["max_workers"]

    def test_設定変更がデフォルト設定を書き換えない(self, write_config):
        """インスタンスの設定変更がクラスのデフォルト設定に影響しないことをテスト"""
        # Given
        original_fields = list(SystemConfig.DEFAULT_CONFIG["extraction"]["default_fields"])
        config = write_config("ui:\n  theme: dark\n")

        # When
        config.get("extraction.default_fields").append("追加フィールド")
        config.set("openai.model", "changed-model")

        # Then
        assert SystemConfig.DEFAULT_CONFIG["extraction"]["default_fields"] == original_fields
        assert SystemConfig.DEFAULT_CONFIG["openai"]["model"] == DEFAULT_MODEL

    def test_APIキー_設定ファイルから取得(self, write_config):
        """設定ファイルのAPIキーを取得できることをテスト"""
        config = write_config('openai:\n  api_key: "key-from-file"\n')

        assert config.get_api_key() == "key-from-file"
        assert config.is_api_key_configured() is True

    def test_APIキー_環境変数を優先(self, write_config, monkeypatch):
        """環境変数のAPIキーが設定ファイルより優先されることをテスト"""
        # Given
        config = write_config('openai:\n  api_key: "key-from-file"\n')
        monkeypatch.setenv(API_KEY_ENV_VAR, "key-from-env")

        # When/Then
        assert config.get_api_key() == "key-from-env"

    def test_APIキー_プレースホルダーは未設定扱い(self, write_config):
        """サンプル設定のままの場合は未設定として扱うことをテスト"""
        config = write_config(
            f'openai:\n  api_key: "${{{API_KEY_ENV_VAR}:-{API_KEY_PLACEHOLDER}}}"\n'
        )

        assert config.get_api_key() is None
        assert config.is_api_key_configured() is False

    @pytest.mark.parametrize("retired_model", sorted(RETIRED_MODELS))
    def test_提供終了モデルはデフォルトモデルに置き換え(self, write_config, retired_model):
        """古い設定ファイルの提供終了モデルが使われないことをテスト"""
        config = write_config(f'openai:\n  model: "{retired_model}"\n')

        assert config.get_model() == DEFAULT_MODEL
        assert config.get_openai_config()["model"] == DEFAULT_MODEL

    def test_対応形式に一般的な拡張子を含む(self, write_config):
        """デフォルトの対応形式に .jpg / .pdf / .tif が含まれることをテスト"""
        config = write_config("ui:\n  theme: light\n")

        assert {".jpg", ".pdf", ".tif"} <= set(config.get_supported_formats())

    def test_抽出フィールドとヒントを保存して読み込む(self, write_config, tmp_path):
        """抽出フィールドの順序とヒントが保存後も保たれることをテスト"""
        # Given
        config = write_config("ui:\n  theme: light\n")
        fields = {"図番": "表題欄の右下", " 品名 ": "", "": "名前のない行は無視"}

        # When
        config.set_extraction_fields(fields)
        config.save()
        reloaded = SystemConfig(str(config.config_path))

        # Then
        assert reloaded.get_extraction_fields() == ["図番", "品名"]
        assert reloaded.get_field_hints() == {"図番": "表題欄の右下"}

    def test_旧形式の設定ファイルでもヒントが壊れない(self, write_config):
        """default_fields だけを持つ旧設定で、存在しないフィールドのヒントが混ざらないことをテスト"""
        config = write_config('extraction:\n  default_fields: ["部品番号", "寸法", "部品番号"]\n')

        assert config.get_extraction_fields() == ["部品番号", "寸法"]
        assert set(config.get_field_hints()) <= {"部品番号", "寸法"}

    def test_エクスポートはAPIキーを含まず元の設定を変えない(self, write_config):
        """エクスポートした設定にAPIキーが含まれず、実行中の設定のAPIキーも消えないことをテスト"""
        # Given
        config = write_config('openai:\n  api_key: "key-from-file"\n')

        # When
        exported = config.export_without_secrets()

        # Then
        assert exported["openai"]["api_key"] == API_KEY_PLACEHOLDER
        assert exported["openai"]["model"] == config.get_model()
        assert config.get_api_key() == "key-from-file"

    def test_インポートは含まれる項目だけを上書きしAPIキーを保つ(self, write_config):
        """エクスポートした設定を取り込んでも、APIキーと取り込み対象外の項目が保たれることをテスト"""
        # Given: APIキーと並列数を設定済みで、エクスポートした設定には別の抽出フィールドが入っている
        max_workers = 2
        config = write_config(
            f'openai:\n  api_key: "key-from-file"\nprocessing:\n  max_workers: {max_workers}\n'
        )
        imported = {
            "openai": {"api_key": API_KEY_PLACEHOLDER, "model": "imported-model"},
            "extraction": {"default_fields": ["図番", "品名"]}
        }

        # When
        config.import_settings(imported)
        reloaded = SystemConfig(str(config.config_path))

        # Then
        assert reloaded.get_api_key() == "key-from-file"
        assert reloaded.get_model() == "imported-model"
        assert reloaded.get_extraction_fields() == ["図番", "品名"]
        assert reloaded.get_processing_config()["max_workers"] == max_workers

    @pytest.mark.parametrize("invalid", [None, "text", ["a", "b"], {"openai": "not-a-section"}])
    def test_インポートは形式の違うファイルを拒否(self, write_config, invalid):
        """設定の形式になっていない内容は取り込まず、現在の設定を変えないことをテスト"""
        config = write_config('openai:\n  model: "current-model"\n')

        with pytest.raises(ValueError):
            config.import_settings(invalid)
        assert config.get_model() == "current-model"

    def test_リセットは初期値に戻しAPIキーを保つ(self, write_config):
        """リセットで設定が初期値に戻り、設定ファイルのAPIキーは残ることをテスト"""
        # Given
        config = write_config(
            'openai:\n  api_key: "key-from-file"\n  model: "custom-model"\n'
            'extraction:\n  default_fields: ["図番"]\n'
        )

        # When
        config.reset_to_defaults()
        reloaded = SystemConfig(str(config.config_path))

        # Then
        assert reloaded.get_model() == DEFAULT_MODEL
        assert reloaded.get_extraction_fields() == SystemConfig.DEFAULT_CONFIG["extraction"]["default_fields"]
        assert reloaded.get_api_key() == "key-from-file"

