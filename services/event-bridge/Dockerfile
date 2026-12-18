# Event-bridge: FastAPI + Uvicorn. Built from the repo root:
#   docker compose build event-bridge
# Holds no database and no storage credentials (least privilege, A2 §2.5).
FROM python:3.12.11-slim

COPY services/event-bridge/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        -r /tmp/requirements.txt \
    && useradd --uid 10040 --no-create-home bridge

WORKDIR /app
COPY shared/ shared/
COPY services/event-bridge/bridge/ bridge/

ENV PYTHONUNBUFFERED=1
USER bridge
# 8001: the port RustFS's webhook target is configured for
EXPOSE 8001
CMD ["uvicorn", "bridge.main:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
