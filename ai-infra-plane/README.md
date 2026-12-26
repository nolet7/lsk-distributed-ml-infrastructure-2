# Architecture 2: Cloud & Kubernetes AI Infrastructure Plane

Private, CPU-runnable serving and cluster plane for the LSK AI Platform. Architecture 1 (`genai-control-plane/`) is the governed LLM/MCP control plane. Architecture 1 routes model `vllm-local` to this plane through its OpenAI-compatible vLLM adapter (`GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1`) and falls back to the mock provider if this plane is down.

Local development and CI are CPU-only. Terraform is formatted and validated only. This repository never runs `terraform apply` and never creates paid cloud resources.

## Architecture

```mermaid
flowchart LR
  subgraph arch1 [Architecture 1 genai-control-plane]
    GW[LLM Gateway]
    VLLM[OpenAI-compatible vLLM adapter]
    GW --> VLLM
  end

  subgraph arch2 [Architecture 2 ai-infra-plane]
    API[FastAPI serving :8001]
    CPU[CPU engine]
    ADP[vLLM adapter]
    TF[Terraform AWS EKS and GCP GKE]
    GITOPS[Helm ArgoCD Rollouts]
    OBS[OTEL Prometheus Grafana SLOs]
    SBX[PII-free staging sandbox]
    API --> CPU
    API --> ADP
  end

  VLLM -->|POST /v1/chat/completions| API
  GITOPS --> API
  API --> OBS
  TF -.-> GITOPS
  SBX --> GITOPS
```

Compose publishes the primary replica on host port `8001` and the secondary replica on host port `8002`. `ReplicaRouter` is an in-process test/library router used by `tests/test_failover.py`; it is not the Compose front door.

## What this plane includes

| Area | Path | Role |
| --- | --- | --- |
| Model serving | `services/model_serving/` | FastAPI `/v1/chat/completions`, `/v1/models`, `/healthz`, `/readyz`, `/metrics`, `/v1/traces`, SSE, CPU engine, vLLM adapter, queueing, degradation, OTel spans |
| Terraform | `infra/terraform/` | AWS VPC/EKS/IRSA/private endpoints plus a GCP GKE + VPC + Workload Identity skeleton |
| Kubernetes GitOps | `k8s/` | Helm chart, HPA, KEDA, PDB, NetworkPolicy, RBAC, ArgoCD, canary Rollouts |
| Staging sandbox | `sandbox/` | Synthetic tickets, invoices, and docs with PII leak verification |
| Observability / SRE | `observability/`, `sre/` | OTEL Collector, Prometheus alerts, SLOs, Grafana, DORA calculator, runbooks |

## Quick start

```bash
cd ai-infra-plane
make install
make test
make run
```

Smoke the OpenAI-compatible API that Architecture 1 expects:

```bash
curl -s http://127.0.0.1:8001/healthz
curl -s http://127.0.0.1:8001/v1/models -H "Authorization: Bearer local-vllm"
curl -s http://127.0.0.1:8001/v1/chat/completions \
  -H "Authorization: Bearer local-vllm" \
  -H "Content-Type: application/json" \
  -d '{"model":"local-cpu-llama","messages":[{"role":"user","content":"ping from architecture 1"}]}'
```

Point Architecture 1 at this backend without changing Architecture 1 source:

```bash
# in genai-control-plane/.env
GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1
```

The Architecture 1 adapter posts to `{base_url}/chat/completions`, which this service exposes as `/v1/chat/completions`. Groups `engineering` and `platform-admin` may request `vllm-local`. If this process is down, Architecture 1 falls back to mock.

## CPU engine and vLLM adapter

- Default `AIP_ENGINE=cpu` uses a deterministic local engine so tests and smoke runs need no GPU.
- Set `AIP_ENGINE=vllm` and `AIP_VLLM_BASE_URL` to proxy a real OpenAI-compatible vLLM server.
- If vLLM fails and `AIP_DEGRADE_TO_CPU=true`, the service returns a CPU completion and `X-Serving-Degraded: cpu`.

## Replica failover library

`services.model_serving.failover.ReplicaRouter` is an in-process library used by tests. It checks primary `/readyz` and, if the primary replica is down, sends the completion to the secondary replica. `tests/test_failover.py` injects a primary fault and asserts the secondary serves the request. Docker Compose does not put this router in front of port `8001`; Architecture 1 talks directly to the primary serving process.

## Kubernetes and GitOps

```bash
helm lint k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-prod.yaml
helm template ai-model-serving k8s/charts/ai-model-serving -f k8s/charts/ai-model-serving/values-prod.yaml
```

The chart enforces non-root, read-only root filesystem, dropped capabilities, HPA, optional KEDA, PDB, IRSA service-account annotations, and zero-trust NetworkPolicy allowlists. ArgoCD ApplicationSet covers dev/staging/prod. Prod canary rollout shifts 10/25/50/100 with Prometheus analysis and abort-on-failure.

## Terraform

```bash
make terraform-fmt
make terraform-validate
```

CI installs Terraform with `hashicorp/setup-terraform` and runs `fmt -check` plus `validate` for each AWS environment and for `infra/terraform/gcp` (GKE, VPC, Workload Identity). Apply is out of scope for automation.

## Staging sandbox

```bash
python -m sandbox --output /tmp/staging.json
python -m sandbox --verify-only /tmp/staging.json
```

Generated emails use `*.example.test`. Person phones use `201-555-00xx` (`201-555-0000` through `201-555-0099`). Invoice billing phones use `201-555-02xx`. Names are marked synthetic. The scanner fails the CLI if real-looking emails, SSNs, payment cards, or non-reserved phones appear.

## Observability and SLOs

- FastAPI requests and streaming completions emit OpenTelemetry spans (`serving.complete`, `serving.stream`).
- In-memory `/v1/traces` is available for local inspection. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to export via OTLP/HTTP.
- Compose runs the OpenTelemetry Collector with `debug` and `logging` trace exporters so startup does not depend on an undefined Jaeger host.
- Availability target: 99.5%
- p95 TTFT target: 750ms
- Error-budget burn-rate alerts: 14.4x / 1h and 6x / 6h
- DORA metrics are computed from recorded deployment and incident events in `sre/dora.py`. Dashboards do not ship fabricated production numbers.

Runbooks:

- `sre/runbooks/model-serving-outage.md`
- `sre/runbooks/canary-rollback.md`
- `sre/runbooks/latency-slo-breach.md`

## Docker Compose

```bash
docker compose up --build
```

This starts CPU primary/secondary serving replicas, the OpenTelemetry Collector, Prometheus, and Grafana. No GPU is required.
