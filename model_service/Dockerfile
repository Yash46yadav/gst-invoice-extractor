FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY model_service/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir \
    --index-url https://download.pytorch.org/whl/cpu torch torchvision
RUN pip install --no-cache-dir -r requirements.txt

COPY model_service/main.py ./model_service/main.py
COPY model_service/lifecycle.py ./model_service/lifecycle.py

RUN useradd --system --create-home gstmodel
USER gstmodel

EXPOSE 8100

CMD ["python", "-m", "uvicorn", "model_service.main:app", "--host", "0.0.0.0", "--port", "8100", "--no-access-log"]
