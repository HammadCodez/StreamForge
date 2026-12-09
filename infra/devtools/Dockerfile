# Type-checking toolchain on the services' Python version. Built once and cached,
# so the mypy gate does not reinstall packages each run (and works on hosts whose
# application-control policy blocks mypy's compiled wheels).
#   docker build -t streamforge-devtools -f infra/devtools/Dockerfile .
#   docker run --rm -v "$PWD:/src:ro" streamforge-devtools
FROM python:3.12.11-slim

RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        mypy==2.4.1 "boto3-stubs[s3]==1.40.40" types-PyYAML==6.0.12.20250915 \
        pika==1.3.2 pytest==8.4.2 PyYAML==6.0.2 boto3==1.40.40 \
        pydantic==2.12.5 pydantic-settings==2.12.0 prometheus-client==0.23.1 \
        fastapi==0.165.2 "sqlalchemy[asyncio]==2.1.10" alembic==1.20.1 aio-pika==10.2.3 \
        pyjwt==2.15.1 bcrypt==5.1.0 httpx==0.29.0 \
        requests==2.34.2 types-requests==2.33.0.20261030 \
    && useradd --uid 10005 --no-create-home dev

WORKDIR /src
USER dev
# Each service's package root is on the path, the way its image lays it out
ENV MYPYPATH=/src/services/worker:/src/services/autoscaler:/src/services/api:/src/services/event-bridge
CMD ["python", "-m", "mypy", "--cache-dir", "/tmp/mypy", "shared", "infra", "services/worker/worker", "services/autoscaler/autoscaler", "services/api/api", "services/api/migrations", "services/event-bridge/bridge", "tests", "e2e"]
