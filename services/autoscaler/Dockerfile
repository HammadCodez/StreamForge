# Compose autoscaler: Python plus the docker CLI and Compose plugin. Built from the repo root.
# The CLI binaries are static Go builds, copied from the official image at a pinned tag
# that matches the host engine (Docker 29.5.3, Compose v5.1.4).
FROM docker:29.5.3-cli AS dockercli

FROM python:3.12.11-slim

COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose

COPY services/autoscaler/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        -r /tmp/requirements.txt \
    && useradd --uid 10020 --no-create-home --home-dir /tmp autoscaler

WORKDIR /app
COPY shared/ shared/
COPY services/autoscaler/autoscaler/ autoscaler/

ENV PYTHONUNBUFFERED=1 HOME=/tmp
USER autoscaler
EXPOSE 9101
CMD ["python", "-m", "autoscaler.main"]
