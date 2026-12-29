FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml uv.lock* ./
COPY src ./src
RUN pip install --upgrade pip && pip wheel --wheel-dir /wheels .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system altoque && useradd --system --gid altoque --create-home altoque
WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels

COPY alembic.ini ./
COPY migraciones ./migraciones
COPY contrato ./contrato
COPY scripts ./scripts

RUN chown -R altoque:altoque /app
USER altoque

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)" || exit 1

CMD ["sh", "-c", "exec uvicorn altoque.composicion.app:crear_app --factory --host 0.0.0.0 --port 8000 --workers ${ALTOQUE_UVICORN_WORKERS:-2} --proxy-headers --forwarded-allow-ips=* --timeout-graceful-shutdown 30"]
