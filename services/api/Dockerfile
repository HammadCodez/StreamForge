# API service: FastAPI + Uvicorn. Built from the repo root:
#   docker compose build api
# The same image runs the one-shot `api-migrate` (alembic upgrade head) before `api` starts.
FROM python:3.12.11-slim

COPY services/api/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        -r /tmp/requirements.txt \
    && useradd --uid 10030 --no-create-home api

WORKDIR /app
COPY shared/ shared/
COPY services/api/alembic.ini alembic.ini
COPY services/api/migrations/ migrations/
COPY services/api/api/ api/

ENV PYTHONUNBUFFERED=1
USER api
EXPOSE 8000
# One worker process: the laptop is CPU-bound by FFmpeg; the API is async and light
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
