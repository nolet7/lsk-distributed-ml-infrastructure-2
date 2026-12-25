# Architecture 2: Cloud & Kubernetes AI Infrastructure Plane

Private, CPU-runnable serving and cluster plane for the LSK AI Platform. Architecture 1 (`genai-control-plane/`) is the governed LLM/MCP control plane. This plane is the OpenAI-compatible private backend that Architecture 1 can fail over to through its vLLM adapter (`GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1`).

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
    RTR[Replica router]
    P[Primary serving replica]
    S[Secondary serving replica]
    CPU[CPU engine]
    ADP[vLLM adapter]
    TF[Terraform VPC EKS IRSA endpoints]
    GITOPS[Helm ArgoCD Rollouts]
    OBS[OTEL Prometheus Grafana SLOs]
    SBX[PII-free staging sandbox]
    RTR --> P
    RTR --> S
    P --> CPU
    P --> ADP
    S --> CPU
  end

  VLLM -->|POST /v1/chat/completions| RTR
  GITOPS --> P
  GITOPS --> S
  P --> OBS
  S --> OBS
  TF -.-> GITOPS
  SBX --> GITOPS
```

## What this plane includes

| Area | Path | Role |
| --- | --- | --- |
| Model serving | `services/model_serving/` | FastAPI `/v1/chat/completions`, `/v1/models`, `/healthz`, `/readyz`, `/metrics`, SSE, CPU engine, vLLM adapter, queueing, degradation |
| Terraform | `infra/terraform/` | VPC, EKS, IRSA, private endpoints, dev/staging/prod stacks |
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

The Architecture 1 adapter posts to `{base_url}/chat/completions`, which this service exposes as `/v1/chat/completions`.

## CPU engine and vLLM adapter

- Default `AIP_ENGINE=cpu` uses a deterministic local engine so tests and smoke runs need no GPU.
- Set `AIP_ENGINE=vllm` and `AIP_VLLM_BASE_URL` to proxy a real OpenAI-compatible vLLM server.
- If vLLM fails and `AIP_DEGRADE_TO_CPU=true`, the service returns a CPU completion and `X-Serving-Degraded: cpu`.

## Failover

`services.model_serving.failover.ReplicaRouter` checks primary `/readyz`. If the primary replica is down, it sends the completion to the secondary replica. `tests/test_failover.py` injects a primary fault and asserts the secondary serves the request.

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

CI installs Terraform with `hashicorp/setup-terraform` and runs `fmt -check` plus `validate` for each environment. Apply is out of scope for automation.

## Staging sandbox

```bash
python -m sandbox --output /tmp/staging.json
python -m sandbox --verify-only /tmp/staging.json
```

Generated emails use `*.example.test`, phones use the `201-555-01xx` reserved range, and names are marked synthetic. The scanner fails the CLI if real-looking emails, SSNs, payment cards, or non-reserved phones appear.

## Observability and SLOs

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
