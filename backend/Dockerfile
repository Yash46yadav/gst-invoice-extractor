FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt "jsonschema>=4.18,<5"

COPY backend/ ./backend/
COPY contracts/ ./contracts/
COPY alembic.ini ./

RUN useradd --system --no-create-home gst
USER gst

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "backend.app.review_main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]