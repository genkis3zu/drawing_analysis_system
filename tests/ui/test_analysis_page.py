"""図面解析ページと、各ページ共通の結果表示（result_views.py）のテスト"""

import io
from pathlib import Path

import openpyxl
import pytest

from src.ui.result_views import (
    COLUMN_SOURCE_TEXT, COLUMN_STATUS, COLUMN_VALUE, NO_VALUE_TEXT, STATUS_CORRECTED,
    STATUS_VERIFIED, build_excel_report
)
from src.utils.excel_manager import LEDGER_SHEET_NAME
from src.utils.ledger import (
    COLUMN_DRAWING, COLUMN_MISSING, COLUMN_REVIEW, STAT_ACCURACY, STAT_FIELD
)
from tests.ui.helpers import (
    DEFAULT_FIELDS, HIGH_CONFIDENCE, MATERIAL, MATERIAL_ROW, PART_NUMBER, PART_NUMBER_ROW,
    click, drawing_bytes, edit_table, find_by_label, messages, metric_values, saved_results,
    table_with_column
)

CORRECTED_MATERIAL = "SUS316"


def upload(app, *names):
    """図面をアップロードして解析する"""
    app.file_uploader[0].set_value(
        [(name, drawing_bytes(), "image/png") for name in names]
    ).run()
    return click(app, "解析開始")


def editor_key(database):
    """最新の解析結果の、確認画面の表のキーを返す"""
    return f"analysis_editor_{saved_results(database)[0].result_id}"


@pytest.fixture
def analyzed_page(open_page):
    """図面を1枚解析し終えた画面（部品番号は高信頼度、材質は低信頼度）"""
    return upload(open_page("analysis"), "drawing.png")


class TestAnalysis:
    """アップロードから解析までのテストクラス"""

    def test_アップロード前は解析ボタンを表示しない(self, open_page):
        """図面がない状態では、読み取る項目だけを案内することをテスト"""
        app = open_page("analysis")

        assert len(app.button) == 0
        assert "、".join(DEFAULT_FIELDS) in messages(app.caption)

    def test_アップロードした図面を解析して一覧表に表示する(self, open_page, config, database):
        """複数の図面を解析し、一覧表示・履歴への保存・図面の保管を行うことをテスト"""
        app = upload(open_page("analysis"), "b.png", "a.png")

        assert not app.exception
        assert "2件の図面を解析しました" in messages(app.success)
        rows = table_with_column(app, COLUMN_DRAWING)
        assert [row[COLUMN_DRAWING] for row in rows] == ["a.png", "b.png"]
        assert rows[0][PART_NUMBER] == DEFAULT_FIELDS[PART_NUMBER][0]
        assert rows[0][COLUMN_REVIEW] == MATERIAL
        assert metric_values(app)["要確認の図面"] == "2"

        # 履歴から図面を見返せるよう、保存先にファイルが残っている
        upload_root = Path(config.get("files.upload_directory"))
        for result in saved_results(database):
            assert Path(result.drawing_path).is_file()
            assert upload_root in Path(result.drawing_path).parents

    def test_同じ名前の図面をまとめてアップロードしても両方解析する(self, open_page, database):
        """別フォルダにある同名の図面が上書きされないことをテスト"""
        upload(open_page("analysis"), "drawing.png", "drawing.png")

        names = sorted(Path(result.drawing_path).name for result in saved_results(database))
        assert names == ["drawing.png", "drawing_2.png"]

    def test_読み取れなかったフィールドは未抽出と表示する(self, open_page, fake_openai):
        """AIが値を返さなかった項目を、要確認ではなく未抽出とすることをテスト"""
        fake_openai.fields = {PART_NUMBER: ("A-123", HIGH_CONFIDENCE), MATERIAL: (None, 0.0)}

        app = upload(open_page("analysis"), "drawing.png")

        row = table_with_column(app, COLUMN_DRAWING)[0]
        assert row[COLUMN_MISSING] == MATERIAL
        assert row[COLUMN_REVIEW] == ""

    def test_解析に失敗した図面は理由とともに表示する(self, open_page, fake_openai, database):
        """APIエラーの内容を画面に表示し、結果としては保存しないことをテスト"""
        fake_openai.error = RuntimeError("レート制限を超えました")

        app = upload(open_page("analysis"), "drawing.png")

        assert not app.exception
        errors = table_with_column(app, "エラー内容")
        assert errors[0]["図面名"] == "drawing.png"
        assert "レート制限を超えました" in errors[0]["エラー内容"]
        assert saved_results(database) == []

    def test_上限を超えたページは解析せず件数を表示する(self, open_page, config, fake_openai):
        """複数ページのファイルを上限まで解析し、残りのページ数を知らせることをテスト"""
        page_limit, page_count = 2, 3
        config.set("files.max_pages_per_file", page_limit)
        app = open_page("analysis")
        app.file_uploader[0].upload(
            "pages.tiff", drawing_bytes("TIFF", pages=page_count), "image/tiff"
        ).run()

        click(app, "解析開始")

        assert len(fake_openai.requests) == page_limit
        rows = table_with_column(app, COLUMN_DRAWING)
        assert [row[COLUMN_DRAWING] for row in rows] == ["pages.tiff (p.1)", "pages.tiff (p.2)"]
        assert f"{page_count - page_limit}ページは解析していません" in messages(app.warning)


class TestReview:
    """図面と並べた確認・修正のテストクラス"""

    def test_変更がなければ保存できない(self, analyzed_page):
        """修正していない状態では保存ボタンが無効であることをテスト"""
        assert find_by_label(analyzed_page.button, "修正を保存（0件）").disabled

    def test_修正を保存すると履歴と表示に反映する(self, analyzed_page, database):
        """表で直した値がデータベースと一覧表の両方に反映されることをテスト"""
        app = edit_table(
            analyzed_page, editor_key(database), edited={MATERIAL_ROW: {COLUMN_VALUE: CORRECTED_MATERIAL}}
        )
        click(app, "修正を保存（1件）")

        assert not app.exception
        saved = saved_results(database)[0].extracted_data[MATERIAL]
        assert saved.value == CORRECTED_MATERIAL
        assert saved.original_value == DEFAULT_FIELDS[MATERIAL][0]

        ledger_row = table_with_column(app, COLUMN_DRAWING)[0]
        assert ledger_row[MATERIAL] == CORRECTED_MATERIAL
        assert ledger_row[COLUMN_REVIEW] == ""
        review_rows = table_with_column(app, COLUMN_SOURCE_TEXT)
        assert review_rows[MATERIAL_ROW][COLUMN_STATUS] == STATUS_CORRECTED
        assert find_by_label(app.button, "修正を保存（0件）").disabled

    def test_確認済みにすると編集中の修正も保存し正解率を集計する(self, analyzed_page, database):
        """確認ボタンだけで修正と承認が保存され、フィールド別の正解率に反映されることをテスト"""
        app = edit_table(
            analyzed_page, editor_key(database), edited={MATERIAL_ROW: {COLUMN_VALUE: CORRECTED_MATERIAL}}
        )
        click(app, "確認済みにする")

        assert not app.exception
        saved = saved_results(database)[0]
        assert saved.is_fully_verified
        assert saved.extracted_data[MATERIAL].value == CORRECTED_MATERIAL

        assert "この図面は確認済みです" in messages(app.success)
        assert find_by_label(app.button, "確認済みにする").disabled
        assert metric_values(app)["確認済みの図面"] == "1"
        review_rows = table_with_column(app, COLUMN_SOURCE_TEXT)
        assert review_rows[PART_NUMBER_ROW][COLUMN_STATUS] == STATUS_VERIFIED
        accuracy = {
            row[STAT_FIELD]: row[STAT_ACCURACY] for row in table_with_column(app, STAT_ACCURACY)
        }
        assert accuracy == {PART_NUMBER: "100%", MATERIAL: "0%"}

    def test_確認前は正解率を表示しない(self, analyzed_page):
        """人が確認していない段階で、正解率があるように見せないことをテスト"""
        accuracy = [row[STAT_ACCURACY] for row in table_with_column(analyzed_page, STAT_ACCURACY)]

        assert accuracy == [NO_VALUE_TEXT] * len(DEFAULT_FIELDS)

    def test_選んだ図面を修正しても他の図面は変わらない(self, open_page, database):
        """確認する図面を切り替えたとき、修正がその図面だけに保存されることをテスト"""
        app = upload(open_page("analysis"), "a.png", "b.png")
        by_name = {result.drawing_name: result for result in saved_results(database)}

        app.selectbox[0].select_index(1).run()
        edit_table(
            app, f"analysis_editor_{by_name['b.png'].result_id}",
            edited={MATERIAL_ROW: {COLUMN_VALUE: CORRECTED_MATERIAL}}
        )
        click(app, "修正を保存（1件）")

        materials = {
            result.drawing_name: result.extracted_data[MATERIAL].value for result in saved_results(database)
        }
        assert materials == {"a.png": DEFAULT_FIELDS[MATERIAL][0], "b.png": CORRECTED_MATERIAL}

    def test_再解析すると新しい結果に置き換わる(self, analyzed_page, fake_openai, database):
        """再解析の結果が一覧に反映され、履歴には追加されることをテスト"""
        fake_openai.fields = {**DEFAULT_FIELDS, MATERIAL: (CORRECTED_MATERIAL, HIGH_CONFIDENCE)}

        app = click(analyzed_page, "再解析")

        assert not app.exception
        rows = table_with_column(app, COLUMN_DRAWING)
        assert [row[MATERIAL] for row in rows] == [CORRECTED_MATERIAL]
        assert len(saved_results(database)) == 2

    def test_再解析に失敗しても元の結果を残す(self, analyzed_page, fake_openai):
        """再解析のエラーを表示し、解析済みの値を失わないことをテスト"""
        fake_openai.error = RuntimeError("接続できません")

        app = click(analyzed_page, "再解析")

        assert "接続できません" in messages(app.error)
        rows = table_with_column(app, COLUMN_DRAWING)
        assert rows[0][MATERIAL] == DEFAULT_FIELDS[MATERIAL][0]


class TestDownload:
    """結果のダウンロードのテストクラス"""

    def test_ExcelとCSVのダウンロードボタンを表示する(self, analyzed_page):
        """解析後にどちらの形式でも出力できることをテスト"""
        labels = " ".join(button.label for button in analyzed_page.download_button)

        assert "Excel" in labels
        assert "CSV" in labels

    def test_Excelレポートに修正後の値が入る(self, analyzed_page, database):
        """ダウンロードするExcelが、修正を反映した一覧シートを持つことをテスト"""
        app = edit_table(
            analyzed_page, editor_key(database), edited={MATERIAL_ROW: {COLUMN_VALUE: CORRECTED_MATERIAL}}
        )
        click(app, "修正を保存（1件）")

        report = build_excel_report(
            app.session_state["analysis_results"], list(DEFAULT_FIELDS), confidence_threshold=0.7
        )

        sheet = openpyxl.load_workbook(io.BytesIO(report))[LEDGER_SHEET_NAME]
        header, first_row = list(sheet.iter_rows(values_only=True))[:2]
        assert dict(zip(header, first_row))[MATERIAL] == CORRECTED_MATERIAL
