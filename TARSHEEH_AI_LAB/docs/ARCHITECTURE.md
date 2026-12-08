# TARSHEEH_AI_LAB — proposed and built architecture

## Stack decision (verified 8 Dec 2026 against PyPI and the local machine)

| Candidate | Latest seen | License | Decision | Why |
|---|---|---|---|---|
| Python | 3.13.18 (installed) | PSF | **Use** | Installed, all libraries support it |
| FastAPI | 0.165.2 | MIT | **Use** | API + webhook + dashboard host |
| PostgreSQL | 16.15 (installed) | PostgreSQL License | **Use** | Data, queue, audit, state in one place |
| pgvector | Python client 0.5.1 (MIT); server extension **not installed here** | PostgreSQL License | Later | No retrieval need yet; employer search is SQL |
| LangGraph | 1.2.25 | MIT | **Dropped for now** | The order flow is a fixed list of steps; a 30-line step table does it. Revisit if agents need branching graphs |
| Temporal | Python SDK 1.37.0 | MIT (SDK and server) | **Dropped for now** | Needs its own server cluster. A Postgres queue with leases gave restart-safe, resumable tasks in the tests. Revisit above ~10 workers or for long human waits |
| LiteLLM | 1.112.3 | MIT (core; enterprise folder separate) | **Dropped for now** | Own gateway is ~300 lines and gives budgets, breaker, policy, logging exactly as needed. LiteLLM stays a drop-in option behind the same interface |
| vLLM | 0.35.0 | Apache-2.0 | **Planned** (not run) | Needs a GPU; none here. The gateway speaks the same OpenAI-style API vLLM serves |
| Redis | client 8.2.0 (MIT); server 7 installed. Server license: changed several times — **verify before use** (UNKNOWN) | Dropped | Not needed: queue and rate limits are in Postgres / memory |
| Docker | CLI present, daemon not running here | Apache-2.0 | Planned for deployment | Lab runs as plain processes via `lab.sh` |
| Next.js | not checked | MIT | **Dropped** | Dashboard is one HTML file served by the API; no build step, RTL works |
| S3 storage | — | — | Planned | Local folder in the lab |
| Cloudflare | — | — | Keep as edge (DNS, TLS, WAF) | Not as runtime |
| Prometheus + Grafana | not checked; Grafana is AGPL-3.0 (UNVERIFIED today) | — | Later | Metrics are in Postgres and shown in the dashboard |

Server-side versions of Temporal, Redis, Grafana and Next.js were **not** checked (UNKNOWN).

## Layers
```
┌────────────────────────── Control Center (dashboard, RTL Arabic / English) ─────────────────────────┐
│ overview · agents · tasks · orders · approvals · models · cost · alerts · permissions · audit · bench │
└──────────────────────────────────────────────┬────────────────────────────────────────────────────────┘
                                               │ REST + role tokens
┌───────────── API (FastAPI) ──────────────────┴───────────────┐
│ /hook/store (HMAC, rate limit, idempotent)  /api/*  /health  │
└───────┬───────────────────────────────────────────┬──────────┘
        │ intake (1 transaction)                    │ read
┌───────v───────────────────────────────────────────v──────────┐
│ PostgreSQL: orders · tasks (queue) · artifacts (state) ·      │
│ approvals · llm_calls · audit_log · outbox · alerts · memory  │
└───────^───────────────────────────────────────────────────────┘
        │ claim (SKIP LOCKED) / heartbeat / complete
┌───────┴──────────── Orchestrator workers ────────────────────┐
│ workflow steps -> Agent runner -> ToolBox (scoped per agent)  │
│ guards: injection scan, output checks, approval gates         │
└───────┬──────────────────────────────────────────────────────┘
        │ complete(task_type, messages)
┌───────v──────────── Model gateway ───────────────────────────┐
│ routes by task type · retries · circuit breaker · budgets ·   │
│ fallback policy (external OFF by default) · call log          │
└───┬───────────────┬──────────────────────┬───────────────────┘
    v               v                      v
 local model     local simulator        Claude / OpenAI
 (vLLM, planned) (tests only)           (optional fallback, disabled)
        all outbound traffic passes the egress guard: loopback + allowlist only; production hosts always refused
```

## Data flow for one order
1. Store sends a signed webhook → API verifies signature, rate limit, inserts the event id (duplicate → 200, nothing else happens).
2. Intake creates customer, order and the first task in one transaction.
3. A worker claims the task with a lease, runs the step's agent, saves the output as an artifact, enqueues the next step — all in one commit.
4. QA runs model checks plus code checks. Fail → approval request. Pass → delivery.
5. Delivery writes a message to `outbox` (mock) with a dedupe key. Sensitive tools (send application) always stop for a human.
6. Every model call, tool call, approval and admin action lands in `llm_calls` / `audit_log`.

## Agent definition (one YAML block per agent, `agents/agents.yaml`)
id, name (Arabic and English), goal, task_type (→ model route), instructions, allowed tools, sensitive tools, limits (max tokens, daily token budget, timeout), memory scope, evaluation (required keys, checks), approval rules. 11 agents defined: order_router, analyst, cv_writer, reviewer, arabic_writer, visibility_plan, employer_list, qa_checker, delivery, apply_agent, wa_reply.

## Code map
`tlab/api` (API + dashboard) · `tlab/orchestrator` (workflow, worker) · `tlab/agents` (registry, runner, tools) · `tlab/gateway` · `tlab/security` (egress, guard, rbac) · `tlab/sim` (model simulator, synthetic data, store simulator) · `bench/` (load, chaos, quality) · `tests/` · `lab.sh` (services, backup, restore test). About 2,800 lines.
