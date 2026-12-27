FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WORKSPACE_ROOT=/app

WORKDIR /app

COPY tokens.css /app/tokens.css
COPY fonts /app/fonts
COPY safety /app/safety
COPY ui /app/ui

EXPOSE 8501

CMD ["python", "ui/console_server.py", "--host", "0.0.0.0", "--port", "8501"]
