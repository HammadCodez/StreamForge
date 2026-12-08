FROM python:3.12.11-slim

RUN pip install --no-cache-dir boto3==1.40.40 \
    && useradd --uid 10002 --no-create-home app

WORKDIR /app
COPY shared/ shared/
COPY infra/rustfs/init/storage_init.py .

USER app
CMD ["python", "storage_init.py"]
