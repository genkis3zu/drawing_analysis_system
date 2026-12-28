"""CLI（main.py）と画面用の補助関数のユニットテスト"""

import os
import subprocess
import sys
from pathlib import Path

from src.ui.views.analysis import unique_path
from src.utils.config import API_KEY_ENV_VAR, CONFIG_PATH_ENV_VAR

PROJECT_ROOT = Path(__file__).parent.parent.parent
COMMAND_TIMEOUT_SECONDS = 120


def run_main(arguments, working_directory, config_path):
    """指定したディレクトリから main.py を実行する"""
    environment = {**os.environ, CONFIG_PATH_ENV_VAR: str(config_path)}
    environment.pop(API_KEY_ENV_VAR, None)
    return subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "main.py"), *arguments],
        cwd=working_directory,
        env=environment,
        capture_output=True,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS
    )


def write_config(directory: Path) -> Path:
    """データベースとログだけをテスト用ディレクトリに向けた設定ファイルを作成

    入力・出力ディレクトリは初期値（data/input などの相対パス）のままにして、
    相対パスがどのディレクトリ基準で解釈されるかを確認できるようにする。
    """
    config_path = directory / "config.yaml"
    config_path.write_text(
        f'database:\n  path: "{directory / "db" / "test.db"}"\n'
        f'logging:\n  file: "{directory / "logs" / "test.log"}"\n',
        encoding="utf-8"
    )
    return config_path


class TestMainCommand:
    """main.py のテストクラス"""

    def test_別のディレクトリから実行しても作業ディレクトリを汚さない(self, tmp_path):
        """設定の相対パスがプロジェクトルート基準で解釈され、実行したディレクトリにファイルを作らないことをテスト"""
        # Given: プロジェクトとは別の空のディレクトリ
        (tmp_path / "settings_dir").mkdir()
        config_path = write_config(tmp_path / "settings_dir")
        working_directory = tmp_path / "elsewhere"
        working_directory.mkdir()

        # When
        completed = run_main(["status"], working_directory, config_path)

        # Then
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert str(config_path) in completed.stdout
        assert list(working_directory.iterdir()) == []

    def test_相対パスの入力ディレクトリは実行したディレクトリ基準(self, tmp_path):
        """--input の相対パスが、実行したディレクトリからの相対パスとして解釈されることをテスト"""
        # Given: 実行するディレクトリの下に、図面のない入力ディレクトリがある
        (tmp_path / "settings_dir").mkdir()
        config_path = write_config(tmp_path / "settings_dir")
        working_directory = tmp_path / "elsewhere"
        (working_directory / "drawings").mkdir(parents=True)

        # When
        completed = run_main(
            ["batch", "--input", "drawings", "--output", "result"], working_directory, config_path
        )

        # Then: 入力ディレクトリは見つかり、処理対象がないことが報告される
        assert str(working_directory / "drawings") in completed.stdout
        assert "処理対象ファイルが見つかりません" in completed.stdout
        assert completed.returncode == 1


class TestUniquePath:
    """アップロードファイルの保存先パスのテストクラス"""

    def test_同名ファイルがなければそのままのパス(self, tmp_path):
        """同じ名前のファイルがない場合、パスを変えないことをテスト"""
        path = tmp_path / "drawing.png"

        assert unique_path(path) == path

    def test_同名ファイルがあれば連番を付ける(self, tmp_path):
        """同じ名前のファイルがある場合、上書きせず連番付きのパスを返すことをテスト"""
        # Given: drawing.png と drawing_2.png が既にある
        path = tmp_path / "drawing.png"
        path.write_bytes(b"first")
        (tmp_path / "drawing_2.png").write_bytes(b"second")

        # When
        result = unique_path(path)

        # Then
        assert result == tmp_path / "drawing_3.png"
        assert not result.exists()
