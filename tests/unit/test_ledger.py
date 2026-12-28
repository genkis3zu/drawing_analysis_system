"""一覧表（台帳）・解析結果モデル・履歴保存のユニットテスト"""

import csv
import io
from pathlib import Path

import openpyxl
import pytest

from src.models.analysis_result import AnalysisResult, ExtractionMethod, ExtractionResult
from src.utils.database import DatabaseManager
from src.utils.excel_manager import LEDGER_SHEET_NAME, ExcelManager
from src.utils.ledger import (
    COLUMN_DRAWING,
    COLUMN_MISSING,
    COLUMN_REVIEW,
    COLUMN_VERIFIED,
    CSV_ENCODING,
    STAT_ACCURACY,
    STAT_CONFIDENCE,
    STAT_CORRECTED,
    STAT_EXTRACTED,
    STAT_FIELD,
    STAT_VERIFIED,
    VERIFIED_MARK,
    build_field_statistics,
    build_ledger_rows,
    collect_field_names,
    find_missing_fields,
    find_review_fields,
    ledger_columns,
    ledger_to_csv,
)

CONFIDENCE_THRESHOLD = 0.7
HIGH_CONFIDENCE = 0.9
LOW_CONFIDENCE = 0.5


def make_result(drawing_path: str, fields: dict, page: int = 1, page_count: int = 1) -> AnalysisResult:
    """フィールド名 -> (値, 信頼度) から解析結果を作成"""
    return AnalysisResult(
        drawing_path=drawing_path,
        extracted_data={
            name: ExtractionResult(field_name=name, value=value, confidence=confidence)
            for name, (value, confidence) in fields.items()
        },
        a4_info={"page": page, "page_count": page_count}
    )


@pytest.fixture
def results():
    """高信頼度・低信頼度・未抽出のフィールドを含む解析結果"""
    return [
        make_result("in/a.png", {
            "部品番号": ("A-1", HIGH_CONFIDENCE), "材質": ("SUS304", LOW_CONFIDENCE), "重量": ("", 0.0)
        }),
        make_result("in/b.pdf", {
            "部品番号": ("B-2", HIGH_CONFIDENCE), "備考": ("試作", HIGH_CONFIDENCE)
        }, page=2, page_count=3),
    ]


class TestLedger:
    """一覧表作成のテストクラス"""

    def test_列は指定フィールドを先頭に出現順で並ぶ(self, results):
        """設定されたフィールドが先頭、それ以外が出現順に続くことをテスト"""
        field_names = collect_field_names(results, preferred_fields=["材質", "部品番号"])

        assert field_names == ["材質", "部品番号", "重量", "備考"]

    def test_低信頼度と未抽出を区別する(self, results):
        """値がある低信頼度フィールドと、値がないフィールドを別々に判定することをテスト"""
        field_names = ["部品番号", "材質", "重量"]

        assert find_review_fields(results[0], field_names, CONFIDENCE_THRESHOLD) == ["材質"]
        assert find_missing_fields(results[0], field_names) == ["重量"]
        # 結果に存在しないフィールドも未抽出として扱う
        assert find_missing_fields(results[1], field_names) == ["材質", "重量"]

    def test_1図面1行の行データを作成(self, results):
        """図面ごとに、フィールドの値・平均信頼度・要確認・未抽出を持つ行ができることをテスト"""
        field_names = collect_field_names(results)

        rows = build_ledger_rows(results, field_names, CONFIDENCE_THRESHOLD)

        assert len(rows) == len(results)
        assert rows[0][COLUMN_DRAWING] == "a.png"
        assert rows[0]["材質"] == "SUS304"
        assert rows[0][COLUMN_REVIEW] == "材質"
        assert rows[0][COLUMN_MISSING] == "重量, 備考"
        # 複数ページのファイルはページ番号付きの図面名になる
        assert rows[1][COLUMN_DRAWING] == "b.pdf (p.2)"
        assert rows[1]["材質"] == ""

    def test_CSVはExcelで開けるBOM付きUTF8(self, results):
        """CSVがBOM付きUTF-8で、列見出しと日本語の値を保持することをテスト"""
        field_names = collect_field_names(results)
        rows = build_ledger_rows(results, field_names, CONFIDENCE_THRESHOLD)

        data = ledger_to_csv(rows, field_names)

        assert data.startswith("\ufeff".encode("utf-8"))
        parsed = list(csv.DictReader(io.StringIO(data.decode(CSV_ENCODING))))
        assert list(parsed[0].keys()) == ledger_columns(field_names)
        assert [row["部品番号"] for row in parsed] == ["A-1", "B-2"]

    def test_Excelの先頭に一覧シートを作成(self, results, tmp_path):
        """バッチ出力の先頭が一覧シートで、低信頼度のセルだけ色付けされることをテスト"""
        manager = ExcelManager({"output_dir": str(tmp_path), "template_dir": str(tmp_path)})

        path = manager.export_batch_results(
            results, tmp_path / "report.xlsx",
            field_names=["部品番号", "材質"], confidence_threshold=CONFIDENCE_THRESHOLD
        )

        workbook = openpyxl.load_workbook(path)
        assert workbook.sheetnames[0] == LEDGER_SHEET_NAME
        sheet = workbook[LEDGER_SHEET_NAME]
        headers = [cell.value for cell in sheet[1]]
        assert headers[:3] == [COLUMN_DRAWING, "部品番号", "材質"]
        assert headers == ledger_columns(["部品番号", "材質", "重量", "備考"])

        first_row = {header: cell for header, cell in zip(headers, sheet[2])}
        assert first_row[COLUMN_DRAWING].value == "a.png"
        assert first_row["材質"].fill.fill_type == "solid"
        assert first_row["部品番号"].fill.fill_type is None
        assert first_row["重量"].fill.fill_type is None


class TestExcelTextCells:
    """Excelへの抽出値の書き込みのテストクラス"""

    def test_イコールで始まる値を数式にしない(self, tmp_path):
        """「=」で始まる抽出値が、数式ではなく文字列としてExcelに書き込まれることをテスト"""
        # Given
        formula_like_value = "=H7"
        result = make_result("in/a.png", {"精度": (formula_like_value, HIGH_CONFIDENCE)})
        result.extracted_data["精度"].raw_value = formula_like_value
        manager = ExcelManager({"output_dir": str(tmp_path), "template_dir": str(tmp_path)})

        # When
        batch_path = manager.export_batch_results([result], tmp_path / "batch.xlsx")
        single_path = manager.export_single_result(result, tmp_path / "single.xlsx")

        # Then: どのシートにも数式セルがなく、値がそのまま入っている
        for path in (batch_path, single_path):
            cells = [
                cell
                for sheet in openpyxl.load_workbook(path)
                for row in sheet.iter_rows()
                for cell in row
            ]
            assert not [cell.coordinate for cell in cells if cell.data_type == "f"]
            assert formula_like_value in [cell.value for cell in cells]


class TestAnalysisResultEditing:
    """解析結果の修正・集計のテストクラス"""

    def test_総合信頼度は抽出できたフィールドの平均(self, results):
        """未抽出フィールド（信頼度0）が総合信頼度を下げないことをテスト"""
        expected = (HIGH_CONFIDENCE + LOW_CONFIDENCE) / 2

        assert results[0].confidence_score == pytest.approx(expected)
        assert results[0].quality_metrics.extraction_completeness == pytest.approx(2 / 3)

    def test_編集された値だけを手動修正として反映(self, results):
        """値が変わったフィールドだけが更新され、手動修正として記録されることをテスト"""
        result = results[0]

        changed = result.apply_edits({"部品番号": "A-1", "材質": "SUS316", "重量": "1.2kg"})

        assert changed == ["材質", "重量"]
        assert result.extracted_data["材質"].value == "SUS316"
        assert result.extracted_data["材質"].extraction_method == ExtractionMethod.MANUAL
        assert result.extracted_data["材質"].confidence == 1.0
        # 変更していないフィールドは元の信頼度のまま
        assert result.extracted_data["部品番号"].confidence == HIGH_CONFIDENCE


class TestVerification:
    """人による確認（確認済み・修正）と正解率集計のテストクラス"""

    def test_確認済みにすると要確認から外れる(self, results):
        """確認済みにした図面は、低信頼度だったフィールドも要確認でなくなることをテスト"""
        result = results[0]
        field_names = ["部品番号", "材質", "重量"]

        newly_verified = result.mark_verified()

        assert newly_verified == field_names
        assert result.is_fully_verified is True
        assert find_review_fields(result, field_names, CONFIDENCE_THRESHOLD) == []
        row = build_ledger_rows([result], field_names, CONFIDENCE_THRESHOLD)[0]
        assert row[COLUMN_VERIFIED] == VERIFIED_MARK

    def test_確認済みでもAIの元の値と信頼度を保持(self, results):
        """確認・修正の後も、AIが返していた値と信頼度を取り出せることをテスト"""
        result = results[0]

        result.apply_edits({"材質": "SUS316"})
        result.mark_verified()

        corrected = result.extracted_data["材質"]
        assert corrected.original_value == "SUS304"
        assert corrected.ai_confidence == LOW_CONFIDENCE
        assert corrected.is_corrected is True
        # 値を変えずに確認しただけのフィールドは「修正あり」にならない
        approved = result.extracted_data["部品番号"]
        assert approved.is_verified is True
        assert approved.is_corrected is False
        assert approved.ai_confidence == HIGH_CONFIDENCE

    def test_未確認の図面は確認済みにならない(self, results):
        """一部のフィールドだけ修正した図面は、確認済みの印が付かないことをテスト"""
        result = results[0]
        result.apply_edits({"材質": "SUS316"})

        row = build_ledger_rows([result], ["部品番号", "材質", "重量"], CONFIDENCE_THRESHOLD)[0]

        assert result.is_fully_verified is False
        assert row[COLUMN_VERIFIED] == ""

    def test_フィールド別の正解率を集計(self, results):
        """確認済みのフィールドのうち、修正せずに済んだ割合が正解率になることをテスト"""
        # Given: 1枚目は材質を修正して確認、2枚目はそのまま確認
        results[0].apply_edits({"材質": "SUS316"})
        results[0].mark_verified()
        results[1].mark_verified()

        # When
        statistics = {
            row[STAT_FIELD]: row
            for row in build_field_statistics(results, ["部品番号", "材質", "重量"])
        }

        # Then: 部品番号は2枚とも正解、材質は1枚のうち1枚を修正
        assert statistics["部品番号"][STAT_VERIFIED] == 2
        assert statistics["部品番号"][STAT_CORRECTED] == 0
        assert statistics["部品番号"][STAT_ACCURACY] == pytest.approx(1.0)
        assert statistics["材質"][STAT_CORRECTED] == 1
        assert statistics["材質"][STAT_ACCURACY] == pytest.approx(0.0)
        # AIが抽出していた値と信頼度で集計する（確認後の値・信頼度ではない）
        assert statistics["材質"][STAT_EXTRACTED] == 1
        assert statistics["材質"][STAT_CONFIDENCE] == pytest.approx(LOW_CONFIDENCE)
        # AIが抽出できなかったフィールドは信頼度の集計対象外
        assert statistics["重量"][STAT_EXTRACTED] == 0
        assert statistics["重量"][STAT_CONFIDENCE] is None

    def test_確認済みがなければ正解率は空(self, results):
        """確認済みのフィールドがない場合、正解率を算出しないことをテスト"""
        statistics = build_field_statistics(results, ["部品番号"])

        assert statistics[0][STAT_VERIFIED] == 0
        assert statistics[0][STAT_ACCURACY] is None


class TestAnalysisHistory:
    """解析履歴の保存・修正・削除のテストクラス"""

    @pytest.fixture
    def database(self, tmp_path):
        return DatabaseManager(str(tmp_path / "test.db"))

    @staticmethod
    def _save(database: DatabaseManager, result: AnalysisResult) -> int:
        return database.save_analysis_result({
            "drawing_path": result.drawing_path,
            "template_id": None,
            "product_type": None,
            "extracted_data": {name: field.to_dict() for name, field in result.extracted_data.items()},
            "confidence_score": result.confidence_score,
            "processing_time": 1.5,
            "a4_info": result.a4_info
        })

    def test_保存した結果を履歴から復元(self, database, results):
        """保存した解析結果を、ページ情報や抽出値を保ったまま復元できることをテスト"""
        for result in results:
            self._save(database, result)

        restored = [AnalysisResult.from_record(record) for record in database.get_analysis_results()]

        # 新しい順に返る
        assert [result.drawing_name for result in restored] == ["b.pdf (p.2)", "a.png"]
        assert restored[1].extracted_data["材質"].value == "SUS304"
        assert restored[1].confidence_score == pytest.approx(results[0].confidence_score)

    def test_修正を履歴に保存(self, database, results):
        """ユーザーの修正が履歴に反映されることをテスト"""
        result_id = self._save(database, results[0])
        results[0].apply_edits({"材質": "SUS316"})

        updated = database.update_analysis_result(
            result_id,
            {name: field.to_dict() for name, field in results[0].extracted_data.items()},
            results[0].confidence_score
        )

        assert updated is True
        restored = AnalysisResult.from_record(database.get_analysis_results()[0])
        assert restored.extracted_data["材質"].value == "SUS316"
        assert restored.extracted_data["材質"].extraction_method == ExtractionMethod.MANUAL

    def test_履歴から削除(self, database, results):
        """指定した解析結果だけが履歴から削除されることをテスト"""
        first_id = self._save(database, results[0])
        self._save(database, results[1])

        deleted = database.delete_analysis_results([first_id])

        assert deleted == 1
        remaining = database.get_analysis_results()
        assert [record["drawing_path"] for record in remaining] == ["in/b.pdf"]

    def test_修正例は修正されたフィールドだけを新しい順に返す(self, database, results):
        """AIの値を人が修正したフィールドだけが修正例になり、同じ内容は1件にまとまることをテスト"""
        # Given: 同じ修正を2枚の図面で行い、もう1枚は値を変えずに確認しただけ
        for _ in range(2):
            corrected = make_result("in/a.png", {
                "部品番号": ("A-1", HIGH_CONFIDENCE), "材質": ("SUS３０４", LOW_CONFIDENCE)
            })
            corrected.extracted_data["材質"].raw_value = "材質 SUS304"
            corrected.apply_edits({"材質": "SUS304"})
            self._save(database, corrected)
        approved = make_result("in/b.png", {"部品番号": ("B-2", HIGH_CONFIDENCE)})
        approved.mark_verified()
        self._save(database, approved)

        # When
        corrections = database.get_recent_corrections(limit=10)

        # Then
        assert corrections == [{
            "field_name": "材質",
            "original_value": "SUS３０４",
            "corrected_value": "SUS304",
            "source_text": "材質 SUS304"
        }]

    def test_修正例は対象フィールドと件数で絞り込む(self, database):
        """対象外のフィールドの修正は含めず、件数の上限を守ることをテスト"""
        # Given: 材質と重量をそれぞれ修正した図面
        for index in range(3):
            result = make_result(f"in/{index}.png", {
                "材質": (f"誤{index}", LOW_CONFIDENCE), "重量": ("", 0.0)
            })
            result.apply_edits({"材質": f"正{index}", "重量": f"{index}kg"})
            self._save(database, result)
        limit = 2

        # When
        corrections = database.get_recent_corrections(limit=limit, field_names=["材質"])

        # Then
        assert len(corrections) == limit
        assert {correction["field_name"] for correction in corrections} == {"材質"}
        assert database.get_recent_corrections(limit=0) == []

    def test_バックアップは指定先に復元可能な形で作成(self, database, results, tmp_path):
        """バックアップが指定したディレクトリに作られ、同じ履歴を読み出せることをテスト"""
        # Given
        self._save(database, results[0])
        backup_dir = tmp_path / "backups"

        # When
        backup_path = database.backup_database(str(backup_dir))

        # Then
        assert Path(backup_path).parent == backup_dir
        restored = DatabaseManager(backup_path).get_analysis_results()
        assert [record["drawing_path"] for record in restored] == ["in/a.png"]

    def test_古い履歴だけを数えて削除(self, database, results):
        """保持期間より前の解析履歴だけが件数に数えられ、削除されることをテスト"""
        # Given: 400日前の履歴と、今日の履歴
        old_id = self._save(database, results[0])
        self._save(database, results[1])
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE analysis_results SET created_at = datetime('now', '-400 days') WHERE result_id = ?",
                (old_id,)
            )
        retention_days = 365

        # When
        old_count = database.count_old_data(retention_days)
        deleted = database.cleanup_old_data(retention_days)

        # Then
        assert old_count == 1
        assert deleted == 1
        assert [record["drawing_path"] for record in database.get_analysis_results()] == ["in/b.pdf"]

    def test_処理に失敗した変更は保存されない(self, database, results):
        """接続の利用中に例外が起きた場合、その変更が取り消されることをテスト"""
        # Given
        self._save(database, results[0])

        # When: 削除した直後に例外が発生
        with pytest.raises(RuntimeError):
            with database.get_connection() as connection:
                connection.execute("DELETE FROM analysis_results")
                raise RuntimeError("処理の途中で失敗")

        # Then
        assert len(database.get_analysis_results()) == 1

