FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    APP_DATABASE_URL=sqlite:///./var/db/standard.db \
    APP_STORAGE_ROOT=./var-standard \
    APP_FRONTEND_DIST=./frontend/dist

WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend ./backend
COPY frontend/dist ./frontend/dist
COPY migrations ./migrations
COPY scripts ./scripts
COPY docs ./docs
COPY var ./var
COPY var-standard ./var-standard

RUN python -m alembic -c backend/alembic.ini upgrade head || true

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/v1/monitoring/live').read()" || exit 1

CMD ["python","-m","uvicorn","app.main:app","--app-dir","backend","--host","0.0.0.0","--port","8000","--workers","1"]
