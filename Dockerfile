# BIZORA - one container: Flask app served by gunicorn, SQLite database on a volume at /data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Kolkata BIZORA_TZ=Asia/Kolkata
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --create-home --uid 1000 bizora && mkdir -p /data /app/instance /app/benchmark_output \
    && chown -R bizora:bizora /data /app/instance /app/benchmark_output /app
USER bizora

ENV BIZORA_DATASET=benchmark OTA_DATABASE=/data/bizora_benchmark.db PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health')"

# One worker: SQLite takes one writer at a time and every write already runs in BEGIN IMMEDIATE; threads serve reads.
CMD ["sh", "-c", "exec gunicorn wsgi:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120 --access-logfile -"]
