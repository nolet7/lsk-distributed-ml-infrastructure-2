.PHONY: install lint test sandbox helm-lint terraform-fmt terraform-validate validate run compose-up

PYTHON ?= python3
export PATH := $(HOME)/.local/bin:$(PATH)

install:
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(PYTHON) -m ruff check services sandbox sre tests

test:
	$(PYTHON) -m pytest -q

sandbox:
	$(PYTHON) -m sandbox --tickets 4 --invoices 3 --documents 3

helm-lint:
	helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-dev.yaml
	helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-staging.yaml
	helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-prod.yaml
	helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-gpu-vllm.yaml
	helm template ai-model-serving k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-prod.yaml >/dev/null

terraform-fmt:
	terraform fmt -check -recursive infra/terraform

terraform-validate:
	@for env in dev staging prod; do \
	  terraform -chdir=infra/terraform/envs/$$env init -backend=false -input=false; \
	  terraform -chdir=infra/terraform/envs/$$env validate; \
	done
	terraform -chdir=infra/terraform/gcp init -backend=false -input=false
	terraform -chdir=infra/terraform/gcp validate

validate: lint test helm-lint terraform-fmt terraform-validate

run:
	$(PYTHON) -m uvicorn services.model_serving.app:app --host 0.0.0.0 --port 8001

compose-up:
	docker compose up --build
