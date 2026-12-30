"""フォルダ一括処理ページのテスト"""

from pathlib import Path

import pytest

from src.utils.config import API_KEY_PLACEHOLDER
from src.utils.ledger import COLUMN_DRAWING
from tests.ui.helpers import (
    click, create_input_directory, drawing_bytes, find_by_label, messages, metric_values,
    saved_results, table_with_column
)

START_BUTTON = "バッチ処理開始"
DRAWING_NAMES = ["a.png", "b.png"]


@pytest.fixture
def input_directory(config) -> Path:
    """図面が入った入力ディレクトリ（対象外のファイルも含む）"""
    directory = create_input_directory(config)
    for name in DRAWING_NAMES:
        (directory / name).write_bytes(drawing_bytes())
    (directory / "memo.txt").write_text("対象外", encoding="utf-8")
    return directory


class TestTargetFiles:
    """処理対象の確認のテストクラス"""

    def test_入力ディレクトリがなければ開始できない(self, open_page):
        """存在しないディレクトリをエラーで知らせ、開始ボタンを無効にすることをテスト"""
        app = open_page("batch")

        assert "入力ディレクトリが存在しません" in messages(app.error)
        assert find_by_label(app.button, START_BUTTON).disabled

    def test_図面がなければ開始できない(self, open_page, config):
        """空のディレクトリでは対応形式を案内し、開始ボタンを無効にすることをテスト"""
        create_input_directory(config)

        app = open_page("batch")

        assert "対応ファイルが見つかりません" in messages(app.warning)
        assert ".pdf" in messages(app.warning)
        assert find_by_label(app.button, START_BUTTON).disabled

    def test_対応形式のファイルだけを一覧に表示する(self, open_page, input_directory):
        """図面以外のファイルが対象に含まれないことをテスト"""
        app = open_page("batch")

        assert [row["ファイル名"] for row in table_with_column(app, "ファイル名")] == DRAWING_NAMES
        assert not find_by_label(app.button, START_BUTTON).disabled

    def test_入力ディレクトリを画面で変更できる(self, open_page, tmp_path):
        """設定とは別のディレクトリを指定して対象を切り替えられることをテスト"""
        other = tmp_path / "other"
        other.mkdir()
        (other / "c.png").write_bytes(drawing_bytes())
        app = open_page("batch")

        find_by_label(app.text_input, "入力ディレクトリ").set_value(str(other)).run()

        assert [row["ファイル名"] for row in table_with_column(app, "ファイル名")] == ["c.png"]


class TestExecution:
    """一括処理の実行のテストクラス"""

    def test_一括処理の結果とExcelレポートを表示する(self, open_page, config, database, input_directory):
        """全図面を解析し、集計・一覧・レポートの保存先を表示することをテスト"""
        app = click(open_page("batch"), START_BUTTON)

        assert not app.exception
        assert "バッチ処理が完了しました" in messages(app.success)
        metrics = metric_values(app)
        assert (metrics["成功"], metrics["エラー"]) == (str(len(DRAWING_NAMES)), "0")
        assert [row[COLUMN_DRAWING] for row in table_with_column(app, COLUMN_DRAWING)] == DRAWING_NAMES
        assert len(saved_results(database)) == len(DRAWING_NAMES)

        reports = list(Path(config.get("files.output_directory")).glob("**/*.xlsx"))
        assert len(reports) == 1
        assert str(reports[0]) in messages(app.info)

    def test_画面で指定したリトライ回数で再試行する(self, open_page, fake_openai, input_directory):
        """画面のリトライ回数が、設定値の代わりに実際の処理へ渡ることをテスト"""
        retry_attempts = 1
        (input_directory / DRAWING_NAMES[1]).unlink()
        fake_openai.error = RuntimeError("一時的なエラー")
        app = open_page("batch")
        find_by_label(app.number_input, "リトライ回数").set_value(retry_attempts).run()

        click(app, START_BUTTON)

        assert len(fake_openai.requests) == 1 + retry_attempts

    def test_すべて失敗した場合は理由を表示する(self, open_page, fake_openai, input_directory):
        """成功が0件でも画面が落ちず、図面ごとのエラーを表示することをテスト"""
        fake_openai.error = RuntimeError("APIに接続できません")

        app = click(open_page("batch"), START_BUTTON)

        assert not app.exception
        assert metric_values(app)["エラー"] == str(len(DRAWING_NAMES))
        errors = table_with_column(app, "エラー内容")
        assert sorted(row["図面名"] for row in errors) == DRAWING_NAMES
        assert all("APIに接続できません" in row["エラー内容"] for row in errors)

    def test_APIキーがなければ実行時にエラーを表示する(self, open_page, config, input_directory):
        """APIキー未設定のまま開始しても、設定方法が分かるエラーになることをテスト"""
        config.set("openai.api_key", API_KEY_PLACEHOLDER)

        app = click(open_page("batch"), START_BUTTON)

        assert not app.exception
        assert "OpenAI APIキーが設定されていません" in messages(app.error)
