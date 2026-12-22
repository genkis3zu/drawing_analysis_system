# src/utils/logging_setup.py

"""CLIとWeb UIで共通のログ設定"""

import logging
from pathlib import Path

from .config import SystemConfig


def setup_logging(config: SystemConfig) -> None:
    """設定に従ってログ出力（ファイルとコンソール）を設定する

    既にハンドラーが設定されている場合は何もしない（Web UIの再実行で重複させないため）。

    Args:
        config: システム設定
    """
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return

    defaults = SystemConfig.DEFAULT_CONFIG['logging']
    log_format = config.get('logging.format', defaults['format'])
    log_file = Path(config.get('logging.file', defaults['file']))
    log_file.parent.mkdir(parents=True, exist_ok=True)

    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    console_handler = logging.StreamHandler()

    logging.basicConfig(
        level=getattr(logging, str(config.get('logging.level', defaults['level'])).upper(), logging.INFO),
        format=log_format,
        handlers=[file_handler, console_handler]
    )
