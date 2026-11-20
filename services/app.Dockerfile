# 통합 백엔드(factory_app) 이미지. 빌드 컨텍스트는 저장소 루트입니다.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app

# opencv-python-headless 런타임 의존성
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY services services
RUN pip install --no-cache-dir \
      ./services/common ./services/erp-api ./services/mes-api ./services/line-api \
      ./services/pdm-api ./services/simulator ./services/vision-service \
      ./services/edge-gateway ./services/ai-service ./services/app \
      paho-mqtt minio

COPY db db
COPY config config
COPY scripts scripts

EXPOSE 8000
CMD ["sh", "-c", "uvicorn factory_app.main:app --host 0.0.0.0 --port ${PORT}"]
