# Type-checking toolchain on the services' Python version. Built once and cached,
# so the mypy gate does not reinstall packages each run (and works on hosts whose
# application-control policy blocks mypy's compiled wheels).
#   docker build -t streamforge-devtools -f infra/devtools/Dockerfile .
#   docker run --rm -v "$PWD:/src:ro" streamforge-devtools
FROM python:3.12.11-slim

RUN pip install --no-cache-dir --default-timeout=120 --root-user-action=ignore \
        mypy==2.4.1 "boto3-stubs[s3]==1.40.40" types-PyYAML==6.0.12.20250915 \
        pika==1.3.2 pytest==8.4.2 PyYAML==6.0.2 boto3==1.40.40 \
    && useradd --uid 10005 --no-create-home dev

WORKDIR /src
USER dev
CMD ["python", "-m", "mypy", "--cache-dir", "/tmp/mypy", "shared", "infra", "tests"]
