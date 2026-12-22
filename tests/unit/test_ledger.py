"""一覧表（台帳）・解析結果モデル・履歴保存のユニットテスト"""

import csv
import io

import openpyxl
import pytest

from src.models.analysis_result import AnalysisResult, ExtractionMethod, ExtractionResult
from src.utils.database import DatabaseManager
from src.utils.excel_manager import LEDGER_SHEET_NAME, ExcelManager
from src.utils.ledger import (
    COLUMN_CONFIDENCE,
    COLUMN_DRAWING,
    COLUMN_MISSING,
    COLUMN_REVIEW,
    CSV_ENCODING,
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
        assert headers[-3:] == [COLUMN_CONFIDENCE, COLUMN_REVIEW, COLUMN_MISSING]
        
        first_row = {header: cell for header, cell in zip(headers, sheet[2])}
        assert first_row[COLUMN_DRAWING].value == "a.png"
        assert first_row["材質"].fill.fill_type == "solid"
        assert first_row["部品番号"].fill.fill_type is None
        assert first_row["重量"].fill.fill_type is None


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
