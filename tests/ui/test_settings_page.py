"""設定ページのテスト"""

from pathlib import Path

import pytest
import yaml

from src.ui.views.settings import FIELD_HINT_COLUMN, FIELD_NAME_COLUMN, FIELDS_EDITOR_KEY
from src.utils.config import (
    API_KEY_ENV_VAR, API_KEY_PLACEHOLDER, DEFAULT_MODEL, RETIRED_MODELS, SystemConfig
)
from tests.ui.helpers import (
    DEFAULT_FIELDS, MATERIAL, PART_NUMBER, PART_NUMBER_ROW, TEST_API_KEY, TEST_MODEL, click,
    edit_table, find_by_label, messages, metric_values, saved_config, saved_results,
    table_with_column
)

NEW_API_KEY = "sk-new-key-9876"
NEW_MODEL = "another-vision-model"


@pytest.fixture
def page(open_page):
    """設定ページを開いた画面"""
    return open_page("settings")


def upload_settings(app, content: str):
    """設定ファイルを選んで取り込む"""
    app.file_uploader[0].upload("config.yaml", content.encode("utf-8"), "text/yaml").run()
    return click(app, "この設定を取り込む")


class TestExtractionFields:
    """抽出フィールドのテストクラス"""

    def test_現在のフィールドを表示する(self, page):
        """設定されているフィールドが順番どおり表に並ぶことをテスト"""
        rows = table_with_column(page, FIELD_NAME_COLUMN)

        assert [row[FIELD_NAME_COLUMN] for row in rows] == list(DEFAULT_FIELDS)

    def test_フィールドの追加とヒントの変更を保存する(self, page):
        """追加した行とヒントが設定ファイルに保存されることをテスト"""
        edit_table(
            page, FIELDS_EDITOR_KEY,
            edited={PART_NUMBER_ROW: {FIELD_HINT_COLUMN: "右下の枠"}},
            added=[{FIELD_NAME_COLUMN: " 重量 ", FIELD_HINT_COLUMN: "kg単位"}]
        )
        click(page, "抽出フィールドを保存")

        assert not page.exception
        assert "抽出フィールドを保存しました（3件）" in messages(page.success)
        saved = saved_config()
        assert saved.get_extraction_fields() == [PART_NUMBER, MATERIAL, "重量"]
        assert saved.get_field_hints() == {PART_NUMBER: "右下の枠", "重量": "kg単位"}

    def test_空の行と重複した名前は保存しない(self, page):
        """入力途中の行や同じ名前の行が、一覧表の列にならないことをテスト"""
        edit_table(page, FIELDS_EDITOR_KEY, added=[
            {}, {FIELD_HINT_COLUMN: "名前なし"}, {FIELD_NAME_COLUMN: MATERIAL}
        ])
        click(page, "抽出フィールドを保存")

        assert not page.exception
        assert saved_config().get_extraction_fields() == list(DEFAULT_FIELDS)

    def test_フィールドを削除して保存する(self, page):
        """削除した行が設定から消えることをテスト"""
        edit_table(page, FIELDS_EDITOR_KEY, deleted=[PART_NUMBER_ROW])
        click(page, "抽出フィールドを保存")

        assert saved_config().get_extraction_fields() == [MATERIAL]


class TestApiSettings:
    """API設定のテストクラス"""

    def test_APIキーは末尾だけを表示する(self, page):
        """画面のどこにもAPIキー全体が表示されないことをテスト"""
        shown = "\n".join(
            messages(elements) for elements in
            (page.success, page.warning, page.info, page.markdown, page.caption, page.text_input)
        )

        assert f"***{TEST_API_KEY[-4:]}" in shown
        assert TEST_API_KEY not in shown

    def test_APIキーを更新する(self, page):
        """入力したキーが保存され、再描画後に結果が表示されることをテスト"""
        find_by_label(page.text_input, "新しいAPIキー").set_value(f" {NEW_API_KEY} ").run()

        click(page, "APIキー更新")

        assert "APIキーを更新しました" in messages(page.success)
        assert saved_config().get_api_key() == NEW_API_KEY

    def test_空のAPIキーでは更新しない(self, page):
        """未入力で押しても、保存済みのキーが消えないことをテスト"""
        click(page, "APIキー更新")

        assert "APIキーを入力してください" in messages(page.error)
        assert saved_config().get_api_key() == TEST_API_KEY

    def test_環境変数のAPIキーを使っていることを表示する(self, monkeypatch, open_page):
        """config.yaml より優先される環境変数が使われていると分かることをテスト"""
        monkeypatch.setenv(API_KEY_ENV_VAR, NEW_API_KEY)

        app = open_page("settings")

        assert f"環境変数 {API_KEY_ENV_VAR}" in messages(app.success)

    def test_モデルとパラメータを保存する(self, page):
        """モデル・解像度・トークン上限・推論の深さがまとめて保存されることをテスト"""
        max_tokens = 12000
        find_by_label(page.text_input, "使用モデル").set_value(NEW_MODEL)
        find_by_label(page.selectbox, "画像の解像度指定").select("low")
        find_by_label(page.number_input, "最大出力トークン数").set_value(max_tokens)
        find_by_label(page.selectbox, "推論の深さ").select("high")

        click(page, "API設定保存")

        assert not page.exception
        assert "API設定を保存しました" in messages(page.success)
        openai_config = saved_config().get_openai_config()
        assert openai_config["model"] == NEW_MODEL
        assert openai_config["image_detail"] == "low"
        assert openai_config["max_tokens"] == max_tokens
        assert openai_config["reasoning_effort"] == "high"

    def test_推論の深さをデフォルトに戻すと設定なしになる(self, config, open_page):
        """表示用の文言がAPIのパラメータとして保存されないことをテスト"""
        config.update("openai.reasoning_effort", "high")
        app = open_page("settings")
        find_by_label(app.selectbox, "推論の深さ").select_index(0)

        click(app, "API設定保存")

        assert saved_config().get("openai.reasoning_effort") is None

    def test_モデルが空なら保存しない(self, page):
        """モデルIDを消した状態で保存できないことをテスト"""
        find_by_label(page.text_input, "使用モデル").set_value("  ")

        click(page, "API設定保存")

        assert "モデルIDを入力してください" in messages(page.error)
        assert saved_config().get_model() == TEST_MODEL

    def test_提供終了モデルを警告する(self, config, open_page):
        """使えないモデルが設定されている場合、代わりに使うモデルを知らせることをテスト"""
        retired_model = sorted(RETIRED_MODELS)[0]
        config.set("openai.model", retired_model)

        app = open_page("settings")

        assert retired_model in messages(app.warning)
        assert find_by_label(app.text_input, "使用モデル").value == DEFAULT_MODEL


class TestApiConnection:
    """API接続テストのテストクラス"""

    def test_設定中のキーとモデルで確認する(self, page, fake_openai):
        """接続テストが、実際に解析で使うキーとモデルを確認することをテスト"""
        click(page, "API接続テスト")

        assert "API接続テスト成功" in messages(page.success)
        assert fake_openai.api_keys == [TEST_API_KEY]
        assert fake_openai.checked_models == [TEST_MODEL]

    def test_失敗の理由を表示する(self, page, fake_openai):
        """接続に失敗したとき、原因を画面に表示することをテスト"""
        fake_openai.error = RuntimeError("model not found")

        click(page, "API接続テスト")

        assert not page.exception
        assert "model not found" in messages(page.error)

    def test_APIキーがなければ接続しない(self, config, open_page, fake_openai):
        """キー未設定ではAPIを呼ばずに知らせることをテスト"""
        config.set("openai.api_key", API_KEY_PLACEHOLDER)

        app = click(open_page("settings"), "API接続テスト")

        assert "APIキーが設定されていません" in messages(app.error)
        assert fake_openai.api_keys == []


class TestSystemSettings:
    """システム設定のテストクラス"""

    def test_ディレクトリを作成して処理設定とともに保存する(self, page, tmp_path):
        """指定したディレクトリが作られ、各設定が保存されることをテスト"""
        new_directory = tmp_path / "new" / "input"
        max_workers, retry_attempts, max_edge_px = 2, 5, 2048
        find_by_label(page.text_input, "入力ディレクトリ").set_value(str(new_directory))
        find_by_label(page.number_input, "並列解析数").set_value(max_workers)
        find_by_label(page.number_input, "リトライ回数").set_value(retry_attempts)
        find_by_label(page.number_input, "画像の長辺の上限").set_value(max_edge_px)

        click(page, "システム設定保存")

        assert not page.exception
        assert "システム設定を保存しました" in messages(page.success)
        assert new_directory.is_dir()
        saved = saved_config()
        assert saved.get("files.input_directory") == str(new_directory)
        assert saved.get_processing_config() == {
            "max_workers": max_workers, "retry_attempts": retry_attempts
        }
        assert saved.get_image_config()["max_upload_edge_px"] == max_edge_px

    def test_作成できないディレクトリはエラーを表示する(self, page, config, tmp_path):
        """ファイルと同じパスを指定しても画面が落ちず、設定ファイルを変えないことをテスト"""
        original = config.get("files.input_directory")
        occupied = tmp_path / "occupied"
        occupied.write_text("ファイル", encoding="utf-8")
        find_by_label(page.text_input, "入力ディレクトリ").set_value(str(occupied))

        click(page, "システム設定保存")

        assert not page.exception
        assert "ディレクトリを作成できませんでした" in messages(page.error)
        assert saved_config().get("files.input_directory") == original


class TestDatabaseManagement:
    """データベース管理のテストクラス"""

    @pytest.fixture
    def history_with_old_result(self, database, save_result):
        """2年前の履歴1件と、新しい履歴1件"""
        old_id = save_result("old.png")
        save_result("new.png")
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE analysis_results SET created_at = datetime('now', '-2 years') WHERE result_id = ?",
                (old_id,)
            )

    def test_履歴の件数を表示する(self, open_page, save_result):
        """保存されている解析履歴の件数が表示されることをテスト"""
        save_result("drawing.png")

        metrics = metric_values(open_page("settings"))

        assert metrics["解析履歴の件数"] == "1"
        assert metrics["データベース状態"] == "正常"

    @pytest.mark.parametrize("button, message", [
        ("データベース最適化", "データベース最適化完了"),
        ("整合性チェック", "データベース整合性: 正常"),
    ])
    def test_保守操作の結果を表示する(self, page, button, message):
        """最適化と整合性チェックが完了を表示することをテスト"""
        click(page, button)

        assert not page.exception
        assert message in messages(page.success)

    def test_バックアップを作成して一覧に表示する(self, open_page, config, save_result):
        """設定した保存先にバックアップができ、一覧に載ることをテスト"""
        save_result("drawing.png")

        app = click(open_page("settings"), "バックアップ作成")

        backups = list(Path(config.get("database.backup_path")).glob("*.db"))
        assert len(backups) == 1
        assert str(backups[0]) in messages(app.success)
        assert [row["ファイル名"] for row in table_with_column(app, "作成日時")] == [backups[0].name]

    def test_古い履歴がなければ削除ボタンを表示しない(self, page):
        """削除対象がないときに、削除操作を出さないことをテスト"""
        assert not any("古い解析履歴を削除" in button.label for button in page.button)

    def test_確認するまで古い履歴を削除できない(self, history_with_old_result, open_page):
        """チェックを入れるまで削除ボタンが無効であることをテスト"""
        app = open_page("settings")

        assert find_by_label(app.button, "古い解析履歴を削除").disabled

    def test_古い履歴だけを削除する(self, history_with_old_result, open_page, database):
        """確認後の削除で、保持期間内の履歴が残ることをテスト"""
        app = open_page("settings")
        find_by_label(app.checkbox, "1件を削除する").check().run()

        click(app, "古い解析履歴を削除")

        assert not app.exception
        assert "1件の解析履歴を削除しました" in messages(app.success)
        assert [result.drawing_name for result in saved_results(database)] == ["new.png"]
        assert metric_values(app)["解析履歴の件数"] == "1"


class TestAdvancedSettings:
    """詳細設定のテストクラス"""

    def test_詳細設定を保存する(self, page):
        """閾値・ログレベル・ページ上限・修正例の件数が保存されることをテスト"""
        threshold, max_pages, correction_examples = 0.85, 10, 0
        find_by_label(page.slider, "信頼度閾値").set_value(threshold)
        find_by_label(page.selectbox, "ログレベル").select("DEBUG")
        find_by_label(page.number_input, "最大解析ページ数").set_value(max_pages)
        find_by_label(page.number_input, "修正例の件数").set_value(correction_examples)

        click(page, "詳細設定保存")

        assert not page.exception
        assert "詳細設定を保存しました" in messages(page.success)
        saved = saved_config()
        assert saved.get("extraction.confidence_threshold") == pytest.approx(threshold)
        assert saved.get("logging.level") == "DEBUG"
        assert saved.get_max_pages_per_file() == max_pages
        assert saved.get_correction_example_limit() == correction_examples


class TestSettingsFile:
    """設定ファイルの取り込み・初期化のテストクラス"""

    def test_取り込んだ設定を入力欄にも反映する(self, page, tmp_path):
        """画面に古い値が残り、次の保存で元に戻ってしまうことがないことをテスト"""
        imported_directory = str(tmp_path / "imported")
        upload_settings(page, yaml.dump({
            "openai": {"model": NEW_MODEL, "api_key": API_KEY_PLACEHOLDER},
            "files": {"input_directory": imported_directory},
            "extraction": {"default_fields": ["図番"]}
        }, allow_unicode=True))

        assert not page.exception
        assert "設定をインポートしました" in messages(page.success)
        assert find_by_label(page.text_input, "使用モデル").value == NEW_MODEL
        assert find_by_label(page.text_input, "入力ディレクトリ").value == imported_directory
        assert [row[FIELD_NAME_COLUMN] for row in table_with_column(page, FIELD_NAME_COLUMN)] == ["図番"]

        saved = saved_config()
        assert saved.get_model() == NEW_MODEL
        assert saved.get_api_key() == TEST_API_KEY

    @pytest.mark.parametrize("content", ["- リスト\n- だけ", "key: [閉じていない"])
    def test_正しくない設定ファイルは取り込まない(self, page, content):
        """形式の違うファイルやYAMLとして読めないファイルで設定を壊さないことをテスト"""
        upload_settings(page, content)

        assert not page.exception
        assert "設定インポートエラー" in messages(page.error)
        assert saved_config().get_model() == TEST_MODEL

    def test_確認するまで初期化できない(self, page):
        """チェックを入れるまでリセットボタンが無効であることをテスト"""
        assert find_by_label(page.button, "設定をリセット").disabled

    def test_初期値に戻してもAPIキーは残す(self, page, monkeypatch, tmp_path):
        """リセット後の入力欄が初期値になり、APIキーは保持されることをテスト"""
        # 初期値の相対パス（database/ など）がテスト用ディレクトリの中に作られるようにする
        monkeypatch.chdir(tmp_path)
        find_by_label(page.checkbox, "すべての設定を初期値に戻す").check().run()

        click(page, "設定をリセット")

        assert not page.exception
        assert "設定を初期値に戻しました" in messages(page.success)
        default_fields = SystemConfig.DEFAULT_CONFIG["extraction"]["default_fields"]
        rows = table_with_column(page, FIELD_NAME_COLUMN)
        assert [row[FIELD_NAME_COLUMN] for row in rows] == default_fields
        assert find_by_label(page.text_input, "使用モデル").value == DEFAULT_MODEL
        assert saved_config().get_api_key() == TEST_API_KEY
