"""解析履歴ページのテスト"""

from src.ui.result_views import COLUMN_VALUE
from src.utils.ledger import COLUMN_DRAWING
from tests.ui.helpers import (
    DEFAULT_FIELDS, MATERIAL, MATERIAL_ROW, click, edit_table, find_by_label, messages,
    saved_results, table_with_column
)

CORRECTED_MATERIAL = "SUS316"


def listed_drawings(app):
    """一覧表に表示されている図面名を表示順に返す"""
    return [row[COLUMN_DRAWING] for row in table_with_column(app, COLUMN_DRAWING)]


class TestHistoryList:
    """履歴の一覧のテストクラス"""

    def test_履歴がなければ案内を表示する(self, open_page):
        """まだ解析していない状態でも画面が落ちないことをテスト"""
        app = open_page("history")

        assert "該当する解析履歴がありません" in messages(app.info)
        assert len(app.dataframe) == 0

    def test_同じフォルダの図面をまとめて図面名順に表示する(self, open_page, database, save_result):
        """新しく解析したフォルダが先で、フォルダ内は図面名順になることをテスト"""
        # 登録順・フォルダ名順のどちらとも異なる並びを期待する
        save_result("z.png", folder="1_older")
        save_result("a.png", folder="2_newer")
        save_result("b.png", folder="2_newer")
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE analysis_results SET created_at = datetime('now', '-1 day')"
                " WHERE drawing_path LIKE '%1_older%'"
            )

        app = open_page("history")

        assert listed_drawings(app) == ["a.png", "b.png", "z.png"]

    def test_図面名で絞り込む(self, open_page, save_result):
        """大文字・小文字を区別せず、図面名の一部で絞り込めることをテスト"""
        save_result("Bracket_01.png")
        save_result("shaft.png")
        app = open_page("history")

        find_by_label(app.text_input, "図面名で絞り込み").set_value(" bracket ").run()

        assert listed_drawings(app) == ["Bracket_01.png"]

    def test_絞り込みはフォルダ名には一致しない(self, open_page, save_result):
        """保存先フォルダの名前で無関係な図面が一致しないことをテスト"""
        save_result("shaft.png", folder="bracket")
        app = open_page("history")

        find_by_label(app.text_input, "図面名で絞り込み").set_value("bracket").run()

        assert "該当する解析履歴がありません" in messages(app.info)


class TestHistoryEdit:
    """履歴の修正・削除のテストクラス"""

    def test_過去の結果を修正して保存できる(self, open_page, database, save_result):
        """履歴で直した値がデータベースに保存され、表示にも反映されることをテスト"""
        result_id = save_result("drawing.png")
        app = open_page("history")

        edit_table(
            app, f"history_editor_{result_id}", edited={MATERIAL_ROW: {COLUMN_VALUE: CORRECTED_MATERIAL}}
        )
        click(app, "修正を保存（1件）")

        assert not app.exception
        assert saved_results(database)[0].extracted_data[MATERIAL].value == CORRECTED_MATERIAL
        assert table_with_column(app, COLUMN_DRAWING)[0][MATERIAL] == CORRECTED_MATERIAL

    def test_選んだ図面だけを履歴から削除する(self, open_page, database, save_result):
        """削除ボタンが、確認中の図面だけを削除することをテスト"""
        save_result("a.png")
        save_result("b.png")
        app = open_page("history")
        find_by_label(app.selectbox, "確認する図面").select_index(1).run()

        click(app, "履歴から削除")

        assert not app.exception
        assert [result.drawing_name for result in saved_results(database)] == ["a.png"]
        assert listed_drawings(app) == ["a.png"]

    def test_最後の1件を削除しても画面が落ちない(self, open_page, database, save_result):
        """履歴が空になったら案内の表示に切り替わることをテスト"""
        save_result("drawing.png")

        app = click(open_page("history"), "履歴から削除")

        assert not app.exception
        assert saved_results(database) == []
        assert "該当する解析履歴がありません" in messages(app.info)

    def test_元の図面がなくても値を確認できる(self, open_page, save_result):
        """図面ファイルが消えていても結果は表示し、再解析だけを無効にすることをテスト"""
        save_result("missing.png", with_file=False)

        app = open_page("history")

        assert "元の図面ファイルが見つからない" in messages(app.info)
        assert find_by_label(app.button, "再解析").disabled
        assert table_with_column(app, COLUMN_DRAWING)[0][MATERIAL] == DEFAULT_FIELDS[MATERIAL][0]
