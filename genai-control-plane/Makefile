PYTHON ?= python3
export PYTHONPATH := $(CURDIR)
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: install lint test eval helm-lint run compose

install:
	$(PYTHON) -m pip install -e ".[dev,langgraph]"

lint:
	$(PYTHON) -m ruff check services evals tests sdk catalog
	$(PYTHON) -m catalog.validate

test:
	$(PYTHON) -m pytest -q

eval:
	$(PYTHON) -m evals.runner

helm-lint:
	helm lint k8s/helm/genai-control-plane
	helm lint k8s/helm/genai-control-plane -f k8s/helm/genai-control-plane/values-dev.yaml
	helm lint k8s/helm/genai-control-plane -f k8s/helm/genai-control-plane/values-prod.yaml
	helm template genai-control-plane k8s/helm/genai-control-plane -f k8s/helm/genai-control-plane/values-prod.yaml >/dev/null

run:
	$(PYTHON) -m uvicorn services.app:app --host 0.0.0.0 --port 8080

compose:
	docker compose up --build
