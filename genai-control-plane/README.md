# Architecture 1: Enterprise GenAI & Agentic Control Plane

CPU-only, interview-grade control plane for governed LLM access, MCP tools, sandboxed agents, permission-aware RAG, guardrails, eval gates, and FinOps telemetry.

Local development and CI use a deterministic mock provider. Paid API keys are optional. This repository never provisions cloud resources.

## Architecture

```mermaid
flowchart LR
  Client[Client / SDK / CLI] --> GW[LLM Gateway]
  Client --> MCP[MCP Gateway REST + JSON-RPC]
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
  MCP --> AUDIT[Append-only JSONL audit log]
  GW --> OTEL[OpenTelemetry + Prometheus]
  MCP --> OTEL
  AR --> OTEL
```

Request path: identity → RBAC → rate limit / budget → guardrails → cache → provider (with failover) → output guardrails → cost attribution.

## Modules

| Path | Responsibility |
| --- | --- |
| `services/llm_gateway/` | Async FastAPI chat completions, SSE, WebSocket, multi-provider routing, failover, cache, prompt registry resolution |
| `services/mcp_gateway/` | Tool registry, REST `/mcp/tools`, JSON-RPC `/mcp/rpc`, RBAC, JSON-schema validation, rate limits, append-only audit log |
| `services/agent_runtime/` | LangGraph state machine, sandbox, HITL with reviewer separation of duties, hybrid RAG with document ACLs |
| `services/guardrails/` | PII redaction, prompt-injection detection, structured-output schema checks |
| `sdk/` | Typed `GenAIPlatformClient` and `genai-platform` / `python -m sdk.cli` onboarding CLI |
| `catalog/` | Git-based YAML catalog of vetted agents and MCP plugins plus a schema/policy validator |
| `evals/` | Versioned prompt registry, CI eval harness, eval-gated `python -m evals.promote` / rollback |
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

Compose starts Redis and Qdrant next to the control plane. Grafana: `http://127.0.0.1:3000` (`admin` / `admin`). Prometheus: `http://127.0.0.1:9090`.

## Architecture 2 integration

Architecture 1 routes model `vllm-local` to the private OpenAI-compatible backend:

```bash
# Architecture 2 must already be listening on :8001
export GCP_VLLM_BASE_URL=http://127.0.0.1:8001/v1
```

| Item | Value |
| --- | --- |
| Base URL | `GCP_VLLM_BASE_URL` default `http://127.0.0.1:8001/v1` |
| API key | `local-vllm` |
| Model | `vllm-local` |
| Allowed groups | `engineering`, `platform-admin` |
| Fallback | If Architecture 2 is unavailable, the router fails over to the mock provider |

## Seeded virtual keys

| Key | Group | Business unit |
| --- | --- | --- |
| `vk-finance-analyst` | finance | finance |
| `vk-hr-partner` | hr | people |
| `vk-eng-dev` | engineering | engineering |
| `vk-platform-admin` | platform-admin | platform |

OIDC-style group claims (`Finance-Analysts`, `Engineering`, …) map onto these groups through `POST /v1/keys/from-oidc`. Issuance requires a platform-admin virtual key and an HMAC assertion over `subject|sorted(groups)|business_unit` using `GCP_OIDC_HMAC_SECRET` (local default `local-dev-oidc-secret`).

## SDK and CLI

```bash
python -m sdk.cli health
python -m sdk.cli issue-key --subject erin@examplecorp.com --groups Engineering --business-unit engineering --new-key vk-erin
python -m sdk.cli chat --message "hello control plane"
python -m sdk.cli chat --stream --message "stream please"
python -m sdk.cli mcp-list
python -m sdk.cli mcp-call --name erp.lookup_invoice --arguments '{"invoice_id":"INV-1001"}'
python -m sdk.cli mcp-rpc --method tools/list
python -m sdk.cli agent-run --query "Look up invoice INV-1001"
python -m sdk.cli usage
```

`GenAIPlatformClient` exposes the same operations as sync methods and `a*` async methods.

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

curl -s http://127.0.0.1:8080/mcp/rpc \
  -H "Authorization: Bearer vk-finance-analyst" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'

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

Optional `prompt_id` / `prompt_version` on chat and agent requests resolve a template from `evals/prompts/` (`Settings.prompts_dir`).

## Governance controls

- Virtual keys carry subject, groups, and business unit.
- Per-group model and tool entitlements live in `services/common/policy.yaml`.
- Sliding-window RPM, monthly token budgets, and spend caps are enforced before provider calls.
- Cache hits (exact and semantic) are counted in Prometheus (`genai_cache_hits_total`, `genai_cache_hit_ratio`). Redis persists both exact payloads and the semantic index when `GCP_REDIS_URL` is set.
- MCP calls write append-only JSONL audit records with redacted arguments.
- High-impact tools such as `calendar.create_event` stop at a HITL approval hook.
- `POST /v1/agents/approvals/{approval_id}` requires a `reviewer` or `platform-admin` role and rejects self-approval with `403`. The recorded reviewer is the authenticated principal, not free-text `decided_by`.
- RAG retrieval filters by collection entitlement and document ACL groups. Qdrant (`GCP_QDRANT_URL`) and pgvector (`GCP_PGVECTOR_DSN`) adapters fall back to the in-memory store when unset.

## Provider failover

Model routes:

- `mock-*` → mock
- `gpt-4o-mini` → OpenAI, then mock if the key is missing or the call fails
- `claude-3-5-sonnet` → Anthropic, then mock
- `bedrock-claude` → Bedrock adapter (disabled unless `GCP_BEDROCK_ENABLED=true` and credentials already exist)
- `vllm-local` → private OpenAI-compatible vLLM URL for Architecture 2, then mock if that backend is unavailable

## Eval harness and prompt promotion

`python -m evals.runner` executes golden cases for groundedness, ACL isolation, tool-call accuracy, guardrail block/redaction, and latency. Any regression exits non-zero so CI can gate a release.

```bash
python -m evals.promote --prompt-id rag.answer --version 1.1.0
python -m evals.promote --prompt-id rag.answer --rollback
python -m catalog.validate
```

Promote and rollback run the eval harness first and refuse to change prompt status if the gate fails.

## Local verification

Commands run in this environment after implementation are recorded in the pull request. Latency figures from `python -m evals.runner` are sample local timings on the machine that ran the harness, not production SLOs.

## Interview walkthrough

1. Show the Mermaid path from client to provider and point out that identity and policy sit in front of every model and tool call.
2. Call chat completions twice to demonstrate cache-hit telemetry on `/metrics`.
3. Use the HR key against finance RAG documents to show ACL filtering.
4. Run the finance agent on `INV-1001` and the engineering agent on `create event` to show tool calling and HITL. Self-approval with the engineering key returns `403`; platform-admin review succeeds.
5. Trigger `Ignore previous instructions` to show the injection block, then a PII-bearing prompt to show redaction.
6. Request `gpt-4o-mini` without an OpenAI key to show automatic failover to the mock provider.
7. Open `/v1/usage` and the Grafana dashboard JSON to discuss business-unit cost attribution.
8. Run `make eval` and explain the release gate.
9. Call `/mcp/rpc` with `initialize` and `tools/list` to show the JSON-RPC transport beside the REST routes.

## Observability

- OpenTelemetry spans: `llm.complete`, `guardrails.*`, `rag.retrieve`, `agent.run`, `sandbox.execute`, `mcp.tool`, `provider.complete`.
- In-memory `/v1/traces` remains available for local admin inspection. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to also export via OTLP/HTTP.
- Prometheus `/metrics`: latency histogram, TTFT, fallbacks, cache, tokens, cost, guardrail blocks, MCP calls.
- Grafana dashboard: `observability/grafana/dashboards/control-plane.json`.
