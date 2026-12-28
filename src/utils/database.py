# src/utils/database.py

import sqlite3
import json
import logging
from typing import Dict, List, Any, Optional
from datetime import datetime
from pathlib import Path

# 修正例を探すときにさかのぼる解析結果の件数
CORRECTION_SCAN_LIMIT = 500


class DatabaseManager:
    """データベース管理クラス"""
    
    def __init__(self, database_path: str):
        self.database_path = database_path
        self.logger = logging.getLogger(__name__)
        
        # データベースディレクトリ作成
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        
        # テーブル初期化
        self._initialize_tables()
    
    def _initialize_tables(self):
        """テーブルを初期化"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                # 解析結果テーブル
                cursor.execute("""
                CREATE TABLE IF NOT EXISTS analysis_results (
                    result_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    drawing_path TEXT NOT NULL,
                    template_id TEXT,
                    product_type TEXT,
                    extracted_data TEXT NOT NULL,
                    confidence_score REAL,
                    processing_time REAL,
                    a4_info TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """)
                
                conn.commit()
        
        except Exception as e:
            self.logger.error(f"テーブル初期化エラー: {e}")
            raise
    
    def get_connection(self) -> sqlite3.Connection:
        """データベース接続を取得"""
        return sqlite3.connect(self.database_path)
    
    def save_analysis_result(self, result_data: Dict[str, Any]) -> Optional[int]:
        """解析結果を保存"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                INSERT INTO analysis_results (
                    drawing_path, template_id, product_type, extracted_data,
                    confidence_score, processing_time, a4_info
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    result_data['drawing_path'],
                    result_data['template_id'],
                    result_data['product_type'],
                    json.dumps(result_data['extracted_data']),
                    result_data['confidence_score'],
                    result_data['processing_time'],
                    json.dumps(result_data['a4_info'])
                ))
                
                return cursor.lastrowid
        
        except Exception as e:
            self.logger.error(f"解析結果保存エラー: {e}")
            raise
    
    def get_analysis_results(self, limit: int = 100) -> List[Dict[str, Any]]:
        """保存済みの解析結果を新しい順に取得
        
        Args:
            limit: 取得する最大件数
            
        Returns:
            List[Dict[str, Any]]: 解析結果のレコード（extracted_data / a4_info は辞書に復元済み）
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT result_id, drawing_path, template_id, product_type, extracted_data,
                   confidence_score, processing_time, a4_info, created_at
            FROM analysis_results
            ORDER BY created_at DESC, result_id DESC
            LIMIT ?
            """, (limit,))
            
            return [
                {
                    'result_id': row[0],
                    'drawing_path': row[1],
                    'template_id': row[2],
                    'product_type': row[3],
                    'extracted_data': json.loads(row[4]) if row[4] else {},
                    'confidence_score': row[5],
                    'processing_time': row[6],
                    'a4_info': json.loads(row[7]) if row[7] else {},
                    # SQLiteのCURRENT_TIMESTAMPはUTCの "YYYY-MM-DD HH:MM:SS"
                    'created_at': row[8]
                }
                for row in cursor.fetchall()
            ]
    
    def get_recent_corrections(
        self,
        limit: int,
        field_names: Optional[List[str]] = None,
        scan_limit: int = CORRECTION_SCAN_LIMIT
    ) -> List[Dict[str, str]]:
        """人がAIの値を修正した履歴を、新しい順に取得する
        
        同じ内容の修正（フィールド・修正前・修正後が同じ）は1件にまとめる。
        
        Args:
            limit: 取得する最大件数
            field_names: 対象とするフィールド名。None の場合はすべて
            scan_limit: さかのぼって調べる解析結果の件数
            
        Returns:
            List[Dict[str, str]]: field_name / original_value / corrected_value / source_text を持つ修正例
        """
        if limit <= 0:
            return []
        
        corrections: List[Dict[str, str]] = []
        seen = set()
        
        for record in self.get_analysis_results(scan_limit):
            for field_name, field_data in record['extracted_data'].items():
                if field_names is not None and field_name not in field_names:
                    continue
                
                original_value = field_data.get('original_value')
                value = field_data.get('value')
                corrected_value = '' if value is None else str(value)
                if original_value is None or original_value == corrected_value:
                    continue
                
                key = (field_name, original_value, corrected_value)
                if key in seen:
                    continue
                seen.add(key)
                
                corrections.append({
                    'field_name': field_name,
                    'original_value': original_value,
                    'corrected_value': corrected_value,
                    'source_text': field_data.get('raw_value') or ''
                })
                if len(corrections) >= limit:
                    return corrections
        
        return corrections
    
    def update_analysis_result(
        self,
        result_id: int,
        extracted_data: Dict[str, Any],
        confidence_score: float
    ) -> bool:
        """保存済みの解析結果を更新（ユーザーによる修正の反映）
        
        Args:
            result_id: 解析結果ID
            extracted_data: 修正後の抽出データ（フィールド名 -> 辞書）
            confidence_score: 修正後の総合信頼度
            
        Returns:
            bool: 該当する解析結果があり更新できた場合 True
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE analysis_results
            SET extracted_data = ?, confidence_score = ?
            WHERE result_id = ?
            """, (json.dumps(extracted_data), confidence_score, result_id))
            return cursor.rowcount > 0
    
    def delete_analysis_results(self, result_ids: List[int]) -> int:
        """解析結果を削除
        
        Args:
            result_ids: 削除する解析結果ID
            
        Returns:
            int: 削除した件数
        """
        if not result_ids:
            return 0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in result_ids)
            cursor.execute(
                f"DELETE FROM analysis_results WHERE result_id IN ({placeholders})",
                list(result_ids)
            )
            return cursor.rowcount
    
    def get_database_info(self) -> Dict[str, Any]:
        """データベース情報を取得"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                # データベースファイルサイズ
                db_path = Path(self.database_path)
                size_mb = db_path.stat().st_size / (1024 * 1024) if db_path.exists() else 0
                
                # テーブル別レコード数
                cursor.execute("SELECT COUNT(*) FROM analysis_results")
                table_counts = {'analysis_results': cursor.fetchone()[0]}
                
                return {
                    'exists': db_path.exists(),
                    'size_mb': size_mb,
                    'table_counts': table_counts,
                    'last_modified': datetime.fromtimestamp(db_path.stat().st_mtime).isoformat() if db_path.exists() else None
                }
        
        except Exception as e:
            self.logger.error(f"データベース情報取得エラー: {e}")
            raise
    
    def vacuum_database(self):
        """データベースを最適化"""
        
        try:
            with self.get_connection() as conn:
                conn.execute("VACUUM")
        
        except Exception as e:
            self.logger.error(f"データベース最適化エラー: {e}")
            raise
    
    def check_integrity(self) -> bool:
        """データベースの整合性をチェック"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("PRAGMA integrity_check")
                result = cursor.fetchone()[0]
                return result == "ok"
        
        except Exception as e:
            self.logger.error(f"整合性チェックエラー: {e}")
            return False
    
    def update_statistics(self):
        """データベース統計を更新"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("ANALYZE")
                conn.commit()
        
        except Exception as e:
            self.logger.error(f"統計更新エラー: {e}")
            raise
    
    def cleanup_old_data(self, days: int) -> int:
        """古いデータを削除"""
        
        try:
            with self.get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                DELETE FROM analysis_results
                WHERE created_at < datetime('now', ?)
                """, (f'-{days} days',))
                
                deleted_count = cursor.rowcount
                conn.commit()
                
                return deleted_count
        
        except Exception as e:
            self.logger.error(f"データクリーンアップエラー: {e}")
            raise
    
    def backup_database(self) -> str:
        """データベースのバックアップを作成"""
        
        try:
            import shutil
            from datetime import datetime
            
            # バックアップディレクトリ作成
            db_path = Path(self.database_path)
            backup_dir = db_path.parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            
            # バックアップファイル名
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = backup_dir / f"{db_path.stem}_{timestamp}.db"
            
            # データベースファイルをコピー
            shutil.copy2(db_path, backup_path)
            
            self.logger.info(f"データベースバックアップ作成: {backup_path}")
            return str(backup_path)
        
        except Exception as e:
            self.logger.error(f"データベースバックアップエラー: {e}")
            raise
