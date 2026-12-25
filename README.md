# LSK Distributed ML Infrastructure

Two-plane AI Platform architecture for interview-grade, CPU-only local development.

## Planes

| Plane | Directory | Scope |
| --- | --- | --- |
| Architecture 1 — Enterprise GenAI & Agentic Control Plane | `genai-control-plane/` | Unified LLM/MCP gateways, identity and spend controls, sandboxed agents, permission-aware RAG, guardrails, eval gates, and observability |
| Architecture 2 — AI Infrastructure Plane | `ai-infra-plane/` | Private model serving (vLLM), GPU/CPU scheduling, and lower-level ML infrastructure (added in a later change) |

Architecture 1 is the governed application control plane. Architecture 2 is the serving and cluster plane that Architecture 1 can call through an OpenAI-compatible vLLM adapter.

## Quick start (Architecture 1)

```bash
cd genai-control-plane
make install
make test
make eval
make run
```

See `genai-control-plane/README.md` for the architecture diagram, API examples, and interview walkthrough.
