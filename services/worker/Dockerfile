# Transcode worker: Python + FFmpeg (Debian 13 package). Built from the repo root:
#   docker compose build worker
FROM python:3.12.11-slim

# FFmpeg pinned to the Debian package version; if Debian drops it from the mirror the
# build fails loudly and the pin is bumped (and the bump recorded), never silently drifts.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg=7:7.1.6-0+deb13u1 \
    && rm -rf /var/lib/apt/lists/*

COPY services/worker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        -r /tmp/requirements.txt \
    && useradd --uid 10010 --no-create-home worker \
    && mkdir -p /scratch && chown worker:worker /scratch

WORKDIR /app
COPY shared/ shared/
COPY services/worker/worker/ worker/

ENV PYTHONUNBUFFERED=1
USER worker
EXPOSE 9100
CMD ["python", "-m", "worker.main"]
