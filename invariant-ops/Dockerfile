# syntax=docker/dockerfile:1

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=UTC

WORKDIR /app

RUN groupadd --system appgroup && useradd --system --gid appgroup appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appgroup /app

COPY requirements-runtime.txt .
RUN pip install --no-cache-dir -r requirements-runtime.txt && pip check

COPY app ./app
RUN chown -R appuser:appgroup /app

USER appuser
RUN python -c "import app.main"
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
