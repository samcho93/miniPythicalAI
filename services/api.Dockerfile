# FastAPI 서비스 공용 이미지. 빌드 컨텍스트는 저장소 루트입니다.
#   --build-arg SERVICE=erp-api --build-arg APP_MODULE=erp_api.main
FROM python:3.12-slim

ARG SERVICE
ARG APP_MODULE
ENV APP_MODULE=${APP_MODULE} PYTHONUNBUFFERED=1

WORKDIR /app
COPY services/common services/common
COPY services/${SERVICE} services/${SERVICE}
RUN pip install --no-cache-dir ./services/common ./services/${SERVICE}

COPY db db
COPY config config

EXPOSE 8000
CMD ["sh", "-c", "uvicorn ${APP_MODULE}:app --host 0.0.0.0 --port 8000"]
