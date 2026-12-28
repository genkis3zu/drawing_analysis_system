# src/utils/ledger.py

"""図面×フィールドの一覧表（台帳）を作成する

複数の解析結果を「1図面 = 1行、1フィールド = 1列」の表にまとめる。
Web UIの一覧表示、Excelの一覧シート、CSV出力で共通して使用する。
"""

import csv
import io
from typing import Any, Dict, List, Optional

from ..models.analysis_result import AnalysisResult

# 一覧表の固定列
COLUMN_DRAWING = '図面名'
COLUMN_CONFIDENCE = '平均信頼度'
COLUMN_REVIEW = '要確認'
COLUMN_MISSING = '未抽出'
COLUMN_VERIFIED = '確認済み'

# 確認済みの図面に付ける印
VERIFIED_MARK = '✓'

# フィールド別の精度表の列
STAT_FIELD = 'フィールド'
STAT_TOTAL = '図面数'
STAT_EXTRACTED = 'AIが抽出'
STAT_VERIFIED = '確認済み'
STAT_CORRECTED = '修正あり'
STAT_ACCURACY = '正解率'
STAT_CONFIDENCE = 'AIの平均信頼度'

# Excelで文字化けしないBOM付きUTF-8
CSV_ENCODING = 'utf-8-sig'

# 要確認・未抽出フィールドの区切り文字
FIELD_LIST_SEPARATOR = ', '


def collect_field_names(
    results: List[AnalysisResult],
    preferred_fields: Optional[List[str]] = None
) -> List[str]:
    """一覧表の列にするフィールド名を集める

    Args:
        results: 解析結果のリスト
        preferred_fields: 先頭に並べるフィールド名（設定された抽出フィールド）

    Returns:
        List[str]: preferred_fields を先頭に、それ以外を出現順に並べたフィールド名
    """
    field_names = list(dict.fromkeys(preferred_fields or []))
    for result in results:
        for name in result.extracted_data:
            if name not in field_names:
                field_names.append(name)
    return field_names


def is_missing(result: AnalysisResult, field_name: str) -> bool:
    """フィールドの値が抽出されていない（図面に記載がない、または読み取れなかった）かどうか"""
    field = result.extracted_data.get(field_name)
    return field is None or format_value(field.value).strip() == ''


def find_review_fields(
    result: AnalysisResult,
    field_names: List[str],
    confidence_threshold: float
) -> List[str]:
    """確認が必要なフィールド（値はあるが信頼度が閾値未満）を返す"""
    return [
        name for name in field_names
        if not is_missing(result, name)
        and result.extracted_data[name].confidence < confidence_threshold
    ]


def find_missing_fields(result: AnalysisResult, field_names: List[str]) -> List[str]:
    """値が抽出されなかったフィールドを返す"""
    return [name for name in field_names if is_missing(result, name)]


def format_value(value: Any) -> str:
    """抽出値を表のセル用のテキストに変換"""
    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return ', '.join(str(item) for item in value)
    return str(value)


def build_ledger_rows(
    results: List[AnalysisResult],
    field_names: List[str],
    confidence_threshold: float
) -> List[Dict[str, Any]]:
    """解析結果を一覧表の行データに変換する

    Args:
        results: 解析結果のリスト
        field_names: 列にするフィールド名
        confidence_threshold: これ未満の信頼度のフィールドを要確認とする閾値

    Returns:
        List[Dict[str, Any]]: 図面名、各フィールドの値、平均信頼度、要確認・未抽出フィールド、
            確認済みの印を持つ行
    """
    rows = []
    for result in results:
        row: Dict[str, Any] = {COLUMN_DRAWING: result.drawing_name}
        for name in field_names:
            field = result.extracted_data.get(name)
            row[name] = format_value(field.value) if field else ''
        row[COLUMN_CONFIDENCE] = result.confidence_score
        row[COLUMN_REVIEW] = FIELD_LIST_SEPARATOR.join(
            find_review_fields(result, field_names, confidence_threshold)
        )
        row[COLUMN_MISSING] = FIELD_LIST_SEPARATOR.join(find_missing_fields(result, field_names))
        row[COLUMN_VERIFIED] = VERIFIED_MARK if result.is_fully_verified else ''
        rows.append(row)
    return rows


def ledger_columns(field_names: List[str]) -> List[str]:
    """一覧表の列名を表示順に返す"""
    return [
        COLUMN_DRAWING, *field_names,
        COLUMN_CONFIDENCE, COLUMN_REVIEW, COLUMN_MISSING, COLUMN_VERIFIED
    ]


def ledger_to_csv(rows: List[Dict[str, Any]], field_names: List[str]) -> bytes:
    """一覧表の行データをCSV（Excelで開けるBOM付きUTF-8）に変換する

    Args:
        rows: build_ledger_rows() の戻り値
        field_names: 列にするフィールド名

    Returns:
        bytes: CSVデータ
    """
    columns = ledger_columns(field_names)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction='ignore', lineterminator='\r\n')
    writer.writeheader()
    for row in rows:
        writer.writerow({**row, COLUMN_CONFIDENCE: f"{row[COLUMN_CONFIDENCE]:.2f}"})
    return buffer.getvalue().encode(CSV_ENCODING)


def build_field_statistics(
    results: List[AnalysisResult],
    field_names: List[str]
) -> List[Dict[str, Any]]:
    """フィールドごとの抽出状況と正解率を集計する

    正解率は、人が確認済みにしたフィールドのうち、AIの値を修正せずに済んだ割合。
    ヒントやモデルを変えたときの効果を、実際の図面で測るために使う。

    Args:
        results: 解析結果のリスト
        field_names: 集計するフィールド名

    Returns:
        List[Dict[str, Any]]: フィールドごとの図面数、AIが抽出した件数、確認済み件数、
            修正件数、正解率（確認済みが0件の場合は None）、AIの平均信頼度（抽出なしの場合は None）
    """
    statistics = []
    for name in field_names:
        fields = [result.extracted_data[name] for result in results if name in result.extracted_data]
        
        # 人が確認した後は value が修正後の値になるため、AIが返した値は original_value を見る
        ai_extracted = [
            field for field in fields
            if (field.original_value if field.is_verified else field.value_text)
        ]
        verified = [field for field in fields if field.is_verified]
        corrected = [field for field in verified if field.is_corrected]
        
        statistics.append({
            STAT_FIELD: name,
            STAT_TOTAL: len(results),
            STAT_EXTRACTED: len(ai_extracted),
            STAT_VERIFIED: len(verified),
            STAT_CORRECTED: len(corrected),
            STAT_ACCURACY: (len(verified) - len(corrected)) / len(verified) if verified else None,
            STAT_CONFIDENCE: (
                sum(field.ai_confidence for field in ai_extracted) / len(ai_extracted)
                if ai_extracted else None
            )
        })
    return statistics
