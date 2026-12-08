FROM python:3.12.11-slim

RUN pip install --no-cache-dir pika==1.3.2 \
    && useradd --uid 10004 --no-create-home app

WORKDIR /app
COPY shared/ shared/
COPY infra/rabbitmq/init/broker_init.py .

USER app
CMD ["python", "broker_init.py"]
