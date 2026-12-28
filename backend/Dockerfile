FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements.lock ./
RUN pip install -r requirements.lock

COPY . .
# Les fichiers restent à root : l'application ne peut pas modifier son propre code.
RUN python -m compileall -q app scripts alembic \
    && useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin sahia \
    && mkdir -p /data/storage /secrets \
    && chown sahia /data/storage

USER sahia
EXPOSE 8000
ENTRYPOINT ["python", "-m", "scripts.with_secrets"]
# Seul le service « web » joint ce port : l'adresse du visiteur qu'il transmet est fiable.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--timeout-keep-alive", "75", "--timeout-graceful-shutdown", "20", "--limit-concurrency", "400", "--backlog", "2048"]
