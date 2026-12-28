# A4図面解析システム（Web UI）
FROM python:3.13-slim

# PDFの読み込みに必要なPoppler（pdftoppm）
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 依存パッケージ（ソースの変更で再インストールが走らないよう先にコピー）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 設定ファイルはボリューム上に置く（UIから変更した設定をコンテナの作り直し後も残すため）
ENV DRAWING_ANALYSIS_CONFIG=/app/config/config.yaml \
    PYTHONUNBUFFERED=1

# 設定・図面と出力・解析履歴・ログ
VOLUME ["/app/config", "/app/data", "/app/database", "/app/logs"]

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"

CMD ["python", "main.py", "ui"]
