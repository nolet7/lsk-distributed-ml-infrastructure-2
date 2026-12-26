FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AIP_ENGINE=cpu \
    AIP_PORT=8001

WORKDIR /app

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin serving

COPY pyproject.toml README.md ./
COPY services ./services
COPY sandbox ./sandbox
COPY sre ./sre

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

USER 10001
EXPOSE 8001

HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz')"

CMD ["python", "-m", "uvicorn", "services.model_serving.app:app", "--host", "0.0.0.0", "--port", "8001"]
