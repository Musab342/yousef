# Task tracker — updated 8 Dec 2026

## COMPLETED
- Environment inspected: 4 vCPU, 15 GB RAM, no GPU, Docker daemon not running, PostgreSQL 16 present, model hosts blocked.
- Read-only production audit (5 Workers, D1 schema, R2, Playbook v49, 24 scheduled tasks, AI cost).
- `TARSHEEH_AI_LAB` created: own database, ports, secrets, services (`lab.sh`).
- Model gateway: routes, retries, circuit breaker, budgets, fallback policy, call log.
- Agent framework: 11 agents, queue with leases, resumable steps, approvals, dead-letter, audit.
- Guards: egress allowlist, injection scan, output rule checks, RBAC, signed idempotent webhook, rate limit.
- Control Center dashboard (Arabic RTL / English), verified in a browser.
- Tests: 25 automated tests. Passed 25 / 25 in 3 of 4 full runs; in one run the random-fault test failed (see Known issues).
- Load, month and spike tests; six failure scenarios — all on the simulator.
- Backup + restore test script; restore verified against live row counts.
- Quality benchmark harness, 9 tasks, 84 checks; simulator arm and a Claude reference arm scored.
- All documents in `docs/`.

## IN PROGRESS
- Nothing running.

## BLOCKED
- Real open-source model run (quality, latency, tokens / s, GPU memory, cost per order): no GPU here; huggingface.co and ollama.com blocked by the network policy.
- Three-way quality comparison: depends on the line above and on a lab-only API key.
- Model license verification from the model cards: same network block.

## PENDING (no approval needed, not done yet)
- PDF / Word rendering service.
- Sandbox connectors (WhatsApp test number, store test webhook).
- Larger benchmark set with a native Arabic reviewer.
- Return 503 (not 500) while the database is down; buffer webhooks during an outage.
- Make the random-fault test deterministic.
- Docker images, TLS, secret manager, metrics exporter, off-site backups.
- Port scheduled tasks (Salla sync, employer feeds, reports) as platform jobs.
- Arabic text for agent goals in the dashboard.

## NEEDS APPROVAL (owner decides; options, no choice made)
1. **Real model test** — (a) allow the model download hosts for this environment and test a small model on CPU (free, slow, weak signal); (b) rent one GPU by the hour for a few days of benchmarking (roughly $0.2–1.7 per hour depending on card, third-party price lists seen today); (c) wait.
2. **Claude comparison arm through the gateway** — (a) create a separate lab-only API key with a small spend cap; (b) keep the in-session reference arm only; (c) skip.
3. **Where the work lives** — the repository is public. (a) new private repository for the lab; (b) keep code in the public repo and audit documents outside git (current state); (c) make this repository private.
4. **Anonymized replay of past orders** for shadow testing — needs an agreed anonymization method before any production row is copied. Not started.
5. Any fix from SECURITY_AUDIT.md in production — each needs owner approval and an R2 backup. None done.

## Known issues
- `test_flaky_model_is_retried_until_success` injects 35% model errors and 10% broken outputs at random; about once in several runs one step exhausts its 3 attempts and is dead-lettered (correct behaviour), which the test counts as a failure.
- API returns 500 for some requests during a database outage.
