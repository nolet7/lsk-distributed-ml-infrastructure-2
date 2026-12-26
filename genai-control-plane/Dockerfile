FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

COPY pyproject.toml README.md ./
COPY services ./services
COPY evals ./evals
COPY sdk ./sdk
COPY catalog ./catalog
COPY observability ./observability

RUN pip install --no-cache-dir \
    "fastapi>=0.115.0" \
    "uvicorn[standard]>=0.32.0" \
    "httpx>=0.27.0" \
    "pydantic>=2.9.0" \
    "pydantic-settings>=2.6.0" \
    "pyyaml>=6.0.2" \
    "jsonschema>=4.23.0" \
    "prometheus-client>=0.21.0" \
    "opentelemetry-api>=1.27.0" \
    "opentelemetry-sdk>=1.27.0" \
    "opentelemetry-instrumentation-fastapi>=0.48b0" \
    "redis>=5.2.0" \
    "websockets>=13.0" \
    "numpy>=1.26.0" \
    "python-multipart>=0.0.12" \
    "psycopg[binary]>=3.2.0" \
    "opentelemetry-exporter-otlp-proto-http>=1.27.0" \
    "langgraph>=0.2.0"

EXPOSE 8080
CMD ["uvicorn", "services.app:app", "--host", "0.0.0.0", "--port", "8080"]
