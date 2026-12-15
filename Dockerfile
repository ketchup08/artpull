FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

COPY frame /app/frame
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir ./frame/server

COPY artpull ./artpull

RUN mkdir -p /data

EXPOSE 8000

CMD ["uvicorn", "artpull.web:app", "--host", "0.0.0.0", "--port", "8000"]
