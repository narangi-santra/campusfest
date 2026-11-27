FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /data && chmod 777 /data

ENV PRODUCTION=1 \
    PYTHONUNBUFFERED=1 \
    GROWTH_DB_PATH=/data/growth_center.db \
    PORT=8000

EXPOSE 8000

CMD ["python3", "server.py"]
