# LSK Distributed ML Infrastructure

Interview-grade, CPU-only AI platform that implements the work expected of a Senior AI Platform Engineer: a governed GenAI control plane and a private model-serving / cluster plane that can run together on a laptop with no GPU, no paid API keys, and no cloud apply.

This repository is a two-plane reference implementation mapped to the platform concerns in the Indicium AI, Alpaca, Preply, and Lyra Health job descriptions: unified LLM and MCP gateways, identity and spend controls, agent runtimes with human review, permission-aware retrieval, eval-gated prompt changes, private model serving, Kubernetes/GitOps, multi-cloud IaC, and OpenTelemetry.

## Two-plane architecture

| Plane | Directory | Scope |
| --- | --- | --- |
| Architecture 1 — Enterprise GenAI & Agentic Control Plane | [`genai-control-plane/`](genai-control-plane/README.md) | Unified LLM/MCP gateways, virtual keys and OIDC onboarding, spend controls, sandboxed agents, HITL review, permission-aware RAG, guardrails, eval gates, SDK/CLI, and observability |
| Architecture 2 — AI Infrastructure Plane | [`ai-infra-plane/`](ai-infra-plane/README.md) | OpenAI-compatible private model serving, CPU engine with optional vLLM adapter, replica failover library, Helm/ArgoCD/Rollouts, AWS and GCP Terraform skeletons, SLOs, and a PII-free staging sandbox |

Architecture 1 is the governed application control plane. Architecture 2 is the serving and cluster plane. Architecture 1 routes the `vllm-local` model to Architecture 2 and falls back to the deterministic mock provider when Architecture 2 is unavailable.

```mermaid
flowchart LR
  Dev[Developer / SDK / CLI] --> GW[Architecture 1 LLM Gateway]
  Dev --> MCP[MCP REST and JSON-RPC]
  Dev --> Agent[Agent Runtime]
  GW --> Guard[Guardrails]
  GW --> Cache[Exact and Semantic Cache]
  GW --> Router[Provider Router]
  Router --> Mock[Mock CPU Provider]
  Router --> VLLM[vLLM adapter]
  VLLM -->|POST http://127.0.0.1:8001/v1/chat/completions| Serve[Architecture 2 FastAPI :8001]
  Serve --> CPU[CPU engine]
  Agent --> RAG[Permission-aware RAG]
  Agent --> HITL[HITL reviewer]
  MCP --> Audit[Append-only JSONL audit]
  GW --> Ledger[Cost ledger]
  GW --> OTEL[OTLP / in-memory traces]
  Serve --> OTEL
```

## Cross-plane wiring

Start Architecture 2 on port `8001`, then point Architecture 1 at it:

| Setting | Value |
| --- | --- |
| Architecture 2 base URL | `http://127.0.0.1:8001/v1` |
| Architecture 1 env | `GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1` |
| Model name | `vllm-local` |
| Bearer token | `local-vllm` |
| Groups allowed to call `vllm-local` | `engineering`, `platform-admin` |
| Fallback | If Architecture 2 is down or returns an error, Architecture 1 fails over to the mock provider |

The Architecture 1 adapter posts to `{GCP_VLLM_BASE_URL}/chat/completions`. Local and CI runs stay on the mock provider unless you start Architecture 2 and request `vllm-local`.

## Repository layout

```text
.
├── README.md
├── DEPLOYMENT.md                 # AWS EKS and GCP GKE operator guide
├── genai-control-plane/          # Architecture 1
│   ├── sdk/                      # Typed Python client and genai-platform CLI
│   ├── catalog/                  # Git-based agent and MCP plugin catalog
│   ├── services/                 # FastAPI gateways, agents, RAG, guardrails
│   ├── evals/                    # Prompt registry, eval harness, promote/rollback
│   ├── k8s/                      # Helm chart for EKS/GKE
│   ├── tests/
│   └── observability/
└── ai-infra-plane/               # Architecture 2
    ├── services/model_serving/   # OpenAI-compatible FastAPI on :8001
    ├── infra/terraform/          # AWS EKS stacks and GCP GKE skeleton
    ├── k8s/                      # Helm, ArgoCD, canary Rollouts
    ├── sandbox/                  # Synthetic staging data
    ├── observability/
    └── sre/
```

## Cloud Deployment

Operator steps for Amazon EKS and Google GKE live in [`DEPLOYMENT.md`](DEPLOYMENT.md). CI still never runs `terraform apply` and never creates paid cloud resources.

| Path | Cluster | Images | Infrastructure | Workloads |
| --- | --- | --- | --- | --- |
| AWS | EKS | Amazon ECR | `ai-infra-plane/infra/terraform/envs/{dev,staging,prod}` | Helm charts for `ai-model-serving` and `genai-control-plane`; optional ArgoCD canary |
| GCP | GKE | Artifact Registry | `ai-infra-plane/infra/terraform/gcp` | Same Helm charts, with Workload Identity on the serving service account |

In cluster, Architecture 1 reaches Architecture 2 at `GCP_VLLM_BASE_URL=http://ai-model-serving-ai-model-serving.ai-infra-dev.svc.cluster.local:8001/v1` when the serving release is `ai-model-serving` in namespace `ai-infra-dev`. Read the cost warning, remote-state notes, verification curls, and teardown commands in [`DEPLOYMENT.md`](DEPLOYMENT.md) before any apply.

## Quickstart — Architecture 1

```bash
cd genai-control-plane
make install
make lint
make test
make eval
make run
```

The control plane listens on `http://127.0.0.1:8080`. Details, seeded keys, and API examples are in [`genai-control-plane/README.md`](genai-control-plane/README.md).

SDK and CLI against a running control plane:

```bash
cd genai-control-plane
python -m sdk.cli health
python -m sdk.cli chat --message "hello control plane"
python -m sdk.cli mcp-rpc --method tools/list
genai-platform usage
```

## Quickstart — Architecture 2

```bash
cd ai-infra-plane
make install
make test
make run
```

The serving plane listens on `http://127.0.0.1:8001`. Helm, kubeconform, and Terraform fmt/validate commands are in [`ai-infra-plane/README.md`](ai-infra-plane/README.md).

## End-to-end cross-plane demo

Terminal 1:

```bash
cd ai-infra-plane
make run
```

Terminal 2:

```bash
cd genai-control-plane
export GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1
make run
```

Terminal 3:

```bash
curl -s http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer vk-platform-admin" \
  -H "Content-Type: application/json" \
  -d '{"model":"vllm-local","messages":[{"role":"user","content":"ping from architecture 1"}]}'
```

A successful response reports `"provider":"vllm"`. If Architecture 2 is stopped, the same request falls back to the mock provider.

## JD mapping

| Role | What this repo demonstrates |
| --- | --- |
| Indicium AI | Governed MCP gateway with REST and JSON-RPC, git-based agent/plugin catalog, HITL separation of duties, eval-gated prompt promote/rollback |
| Alpaca | Private OpenAI-compatible serving, Helm/GitOps, AWS EKS Terraform, GCP GKE + VPC + Workload Identity skeleton validated in CI |
| Preply | Developer SDK/CLI onboarding, virtual keys and OIDC exchange, streaming chat, usage/cost ledger |
| Lyra Health | Permission-aware RAG, PII/guardrails, append-only audit, CPU-only local/CI path with no paid keys |

## Constraints

- Local development and CI are CPU-only.
- Paid API keys are optional; the mock provider is the default.
- Terraform is formatted and validated only. This repository never runs `terraform apply` and never creates paid cloud resources.
- Cloud apply, image push, and cluster teardown steps are documented in [`DEPLOYMENT.md`](DEPLOYMENT.md) for operators. Those steps are outside CI.
