# TARSHEEH AI LAB — project master plan

Goal: run Tarsheeh's agents 24/7 on our own servers, independent of any single model provider, with Claude / OpenAI as optional fallback. Production stays untouched until the owner approves each switch.

Rules in force: isolated lab only · production read-only · no real external effects · no secrets in logs · synthetic data only · stop and ask before cost, servers, permissions or destructive actions · UNKNOWN for anything unverified.

| Phase | Deliverable | State |
|---|---|---|
| 1 Audit | 10 audit documents in `docs/` | Done (read-only) |
| 2 Architecture | `docs/ARCHITECTURE.md`, stack verified, items dropped with reasons | Done; server-side versions of some tools UNKNOWN |
| 3 Model gateway | Gateway built and tested | Done on simulator. **Model choice blocked**: no GPU, model hosts blocked |
| 4 Agent framework | Registry, lifecycle, queue, workflow, approvals, retries, audit, resumable state; 11 agents | Done |
| 5 Dashboard | Control Center, Arabic RTL + English, 13 tabs | Done; checked in a headless browser |
| 6 End-to-end run | Full test order incl. model failure, retry, restart resume | Done on simulator |
| 7 Performance | Load 10–100, month 1,000, spike, six failure scenarios | Done on simulator; real-model numbers UNKNOWN |
| 8 Quality benchmark | Harness + rubric + saved outputs | Harness done; local-model and gateway Claude arms **not run** |
| 9 Security & reliability | Controls + backup / restore test | Done for lab scope; TLS, secret manager, off-site backup not built |
| 10 Migration plan | `docs/MIGRATION_PLAN.md` | Done (plan only) |

## Next steps (in order)
1. Owner decisions (see TASK_TRACKER → NEEDS APPROVAL).
2. Run 2–3 candidate open models on a rented GPU; fill the benchmark; pick routes per task type.
3. Grow the benchmark to 50–100 cases per task with a native Arabic reviewer.
4. Build rendering (PDF / Word) and sandbox connectors.
5. Shadow run on anonymized orders, then canary on TEST customers.

## Done means (from the brief) — honest status
| Criterion | Status |
|---|---|
| Platform runs approved tasks without Claude | Yes, mechanically — with a simulator, not a real model |
| Agents work in the lab | Yes (simulator) |
| Dashboard works | Yes |
| Full test order cycle passes | Yes (simulator) |
| Tasks survive failures and resume | Yes, measured |
| Performance tests documented | Yes (platform only) |
| Quality comparison reports exist | **No** — harness and reference arm only |
| Backup and restore plan exists | Yes, and a restore was run |
| No secrets exposed | Yes |
| Production untouched | Yes — read calls only |
