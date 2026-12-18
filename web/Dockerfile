# web: веб-форма живой расшифровки трансляций Телемоста с именами говорящих и подсказками bb.
# Внутри Python, ffmpeg, tesseract (подписи участников) и FastAPI; речь распознаёт SpeechKit через сервис relay,
# поэтому ключа SpeechKit этому контейнеру не нужно. Подсказки — через API сервиса bb. Настройки — из .env.
FROM python:3.12-alpine
RUN apk add --no-cache ffmpeg tzdata tesseract-ocr tesseract-ocr-data-rus tesseract-ocr-data-eng \
 && pip install --no-cache-dir "websockets>=14,<16" "numpy>=2,<3" "fastapi>=0.115,<1" "uvicorn>=0.30,<1" \
      "python-multipart>=0.0.9" "pydantic-settings>=2.4,<3" "httpx>=0.27,<1" \
 && tesseract --list-langs
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY . .
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
