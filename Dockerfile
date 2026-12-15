FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    SMARTPOST_DATA_DIR=/tmp/smartpost-data \
    SMARTPOST_WEB_HOST=0.0.0.0

WORKDIR /app
COPY requirements-web.txt /app/requirements-web.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r /app/requirements-web.txt \
    && python -m playwright install --with-deps --only-shell chromium

COPY app /app/app
COPY assets /app/assets
COPY config.default.yaml web_server.py /app/
RUN mkdir -p /tmp/smartpost-data

CMD ["python", "web_server.py"]
