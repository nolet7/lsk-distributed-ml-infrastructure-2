# Architecture 1: Enterprise GenAI & Agentic Control Plane

CPU-only, interview-grade control plane for governed LLM access, MCP tools, sandboxed agents, permission-aware RAG, guardrails, eval gates, and FinOps telemetry.

Local development and CI use a deterministic mock provider. Paid API keys are optional. This repository never provisions cloud resources.

## Architecture

```mermaid
flowchart LR
  Client[Client / Agent] --> GW[LLM Gateway]
  Client --> MCP[MCP Gateway]
  Client --> AR[Agent Runtime]
  GW --> GR[Guardrails]
  AR --> GR
  AR --> RAG[Permission-aware RAG]
  AR --> SB[Tool Sandbox]
  SB --> MCP
  MCP --> ENT[ERP / ServiceNow / Databricks]
  GW --> CACHE[Exact + Semantic Cache]
  GW --> RT[Provider Router]
  RT --> MOCK[Mock CPU Provider]
  RT --> OAI[OpenAI]
  RT --> ANT[Anthropic]
  RT --> BR[Bedrock Adapter]
  RT --> VLLM[vLLM OpenAI-compat]
  GW --> LEDGER[Cost Ledger / Budgets]
  MCP --> AUDIT[Immutable Audit Log]
  GW --> OTEL[OpenTelemetry + Prometheus]
  MCP --> OTEL
  AR --> OTEL
```

Request path: identity → RBAC → rate limit / budget → guardrails → cache → provider (with failover) → output guardrails → cost attribution.

## Modules

| Path | Responsibility |
| --- | --- |
| `services/llm_gateway/` | Async FastAPI chat completions, SSE, WebSocket, multi-provider routing, failover, cache |
| `services/mcp_gateway/` | Tool registry, `list_tools`, RBAC, JSON-schema validation, rate limits, audit log |
| `services/agent_runtime/` | LangGraph state machine, sandbox, HITL, hybrid RAG with document ACLs |
| `services/guardrails/` | PII redaction, prompt-injection detection, structured-output schema checks |
| `evals/` | Versioned prompt registry and CI eval harness with non-zero exit on regression |
| `observability/` | Prometheus scrape config and Grafana dashboard JSON |

## Quickstart (CPU, no API keys)

```bash
cd genai-control-plane
make install
make lint
make test
make eval
make run
```

Service listens on `http://127.0.0.1:8080`.

Optional full stack (still CPU-only):

```bash
docker compose up --build
```

Grafana: `http://127.0.0.1:3000` (`admin` / `admin`). Prometheus: `http://127.0.0.1:9090`.

## Seeded virtual keys

| Key | Group | Business unit |
| --- | --- | --- |
| `vk-finance-analyst` | finance | finance |
| `vk-hr-partner` | hr | people |
| `vk-eng-dev` | engineering | engineering |
| `vk-platform-admin` | platform-admin | platform |

OIDC-style group claims (`Finance-Analysts`, `Engineering`, …) map onto these groups through `POST /v1/keys/from-oidc`. Issuance requires a platform-admin virtual key and an HMAC assertion over `subject|sorted(groups)|business_unit` using `GCP_OIDC_HMAC_SECRET` (local default `local-dev-oidc-secret`).

## API examples

```bash
curl -s http://127.0.0.1:8080/health

curl -s http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer vk-platform-admin" \
  -H "Content-Type: application/json" \
  -d '{"model":"mock-chat","messages":[{"role":"user","content":"hello control plane"}]}'

curl -N http://127.0.0.1:8080/v1/chat/completions \
  -H "Authorization: Bearer vk-platform-admin" \
  -H "Content-Type: application/json" \
  -d '{"model":"mock-chat","stream":true,"messages":[{"role":"user","content":"stream please"}]}'

curl -s http://127.0.0.1:8080/mcp/tools \
  -H "Authorization: Bearer vk-finance-analyst"

curl -s http://127.0.0.1:8080/mcp/tools/call \
  -H "Authorization: Bearer vk-finance-analyst" \
  -H "Content-Type: application/json" \
  -d '{"name":"erp.lookup_invoice","arguments":{"invoice_id":"INV-1001"}}'

curl -s http://127.0.0.1:8080/v1/rag/query \
  -H "Authorization: Bearer vk-finance-analyst" \
  -H "Content-Type: application/json" \
  -d '{"query":"invoice INV-1001 payment release"}'

curl -s http://127.0.0.1:8080/v1/agents/run \
  -H "Authorization: Bearer vk-finance-analyst" \
  -H "Content-Type: application/json" \
  -d '{"query":"Look up invoice INV-1001"}'
```

## Governance controls

- Virtual keys carry subject, groups, and business unit.
- Per-group model and tool entitlements live in `services/common/policy.yaml`.
- Sliding-window RPM, monthly token budgets, and spend caps are enforced before provider calls.
- Cache hits (exact and semantic) are counted in Prometheus (`genai_cache_hits_total`, `genai_cache_hit_ratio`).
- MCP calls write immutable JSONL audit records with redacted arguments.
- High-impact tools such as `calendar.create_event` stop at a HITL approval hook.
- RAG retrieval filters by collection entitlement and document ACL groups.

## Provider failover

Model routes:

- `mock-*` → mock
- `gpt-4o-mini` → OpenAI, then mock if the key is missing or the call fails
- `claude-3-5-sonnet` → Anthropic, then mock
- `bedrock-claude` → Bedrock adapter (disabled unless `GCP_BEDROCK_ENABLED=true` and credentials already exist)
- `vllm-local` → private OpenAI-compatible vLLM URL for Architecture 2

## Eval harness

`python -m evals.runner` executes golden cases for groundedness, ACL isolation, tool-call accuracy, guardrail block/redaction, and latency. Any regression exits non-zero so CI can gate a release.

Prompt registry files live in `evals/prompts/` with semantic versions and `rollback_to` metadata.

## Local verification

Commands run in this environment after implementation:

```text
ruff check services evals tests
# All checks passed!

pytest -q
# 30 passed

python -m evals.runner
# passed: true
# groundedness: 1.0
# tool_call_accuracy: 1.0
# guardrail_block_rate: 1.0
# redaction_rate: 1.0
# p95_latency_ms: 6.937821999997595
```

## Interview walkthrough

1. Show the Mermaid path from client to provider and point out that identity and policy sit in front of every model and tool call.
2. Call chat completions twice to demonstrate cache-hit telemetry on `/metrics`.
3. Use the HR key against finance RAG documents to show ACL filtering.
4. Run the finance agent on `INV-1001` and the engineering agent on `create event` to show tool calling and HITL.
5. Trigger `Ignore previous instructions` to show the injection block, then a PII-bearing prompt to show redaction.
6. Request `gpt-4o-mini` without an OpenAI key to show automatic failover to the mock provider.
7. Open `/v1/usage` and the Grafana dashboard JSON to discuss business-unit cost attribution.
8. Run `make eval` and explain the release gate.

## Observability

- OpenTelemetry spans: `llm.complete`, `guardrails.*`, `rag.retrieve`, `agent.run`, `sandbox.execute`, `mcp.tool`, `provider.complete`.
- Prometheus `/metrics`: latency histogram, TTFT, fallbacks, cache, tokens, cost, guardrail blocks, MCP calls.
- Grafana dashboard: `observability/grafana/dashboards/control-plane.json`.
