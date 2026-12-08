# Security and reliability — lab

Status per requirement. "Tested" means an automated test in `tests/test_lab.py` or a chaos run exercised it.

| Requirement | Status | How |
|---|---|---|
| Full isolation from production | **Tested** | Own folder, database, ports, secrets. Egress guard allows loopback and an allowlist only; production hostnames (store, Workers, WhatsApp provider, payment, Cloudflare API) are refused even if someone adds them to the allowlist |
| No real external effects | **Tested** | Customer messages and applications go to the `outbox` table. External model calls in all runs: 0 |
| RBAC | **Tested** | viewer / operator / admin; tokens stored hashed; each action mapped to a minimum role |
| Secrets | Built | Generated locally under `var/secrets` (git-ignored, mode 600), read by name, never logged. No production key exists in the lab. Production target: a secret manager — not built |
| Encrypted connections | **Not built** | Lab is localhost only. Production target: TLS at the edge, TLS to Postgres, private network between services |
| Backups | **Tested (manually)** | `./lab.sh backup` → compressed dump + SHA-256, keeps 14. Measured: 0.2 s for the lab database |
| Restore plan | **Tested (manually)** | `./lab.sh restore-test` restores into a scratch database, compares row counts for every table with the live one. Result: RESTORE_OK in 0.6 s. Not yet scheduled, not yet off-machine |
| Audit logs | **Tested** | `audit_log` for approvals, retries, agent start / stop, policy changes; `llm_calls` for every model call |
| Rate limiting | **Tested** | Per-source limit on the webhook |
| Idempotency | **Tested** | Webhook event id is a primary key; outbox has a unique dedupe key. 150 duplicate webhooks → 50 orders, 0 duplicate messages |
| Retries + dead-letter queue | **Tested** | Backoff per agent; exhausted tasks go to `dead` with an alert; manual retry from the dashboard |
| Prompt-injection defences | **Tested (pattern level)** | Customer text is wrapped as data, scanned for instruction patterns, and outputs are checked in code. This stops known patterns; it is not a guarantee against a new attack on a real model — UNKNOWN until tested with one |
| No cross-agent / cross-customer leakage | **Tested** | Memory is scoped per customer; QA code check looks for other customers' phone, email or name in the output |
| Human-in-the-loop | **Tested** | Approval gate for QA failures and sensitive tools; approve / reject from the dashboard; decision audited |
| Scoped tools | **Tested** | Each agent gets only the tools in its definition; anything else raises PermissionDenied |
| Business rules in code | **Tested** | No job promise, no reply date, no LinkedIn login request, no placeholders, no invented employers or figures |
| Resumable state | **Tested** | Each step's output saved; restart resumes at the next unfinished step |

## Known gaps (honest list)
1. No TLS, no secret manager, no off-site backup — lab scope.
2. API answers 500 instead of 503 for some requests while the database is down.
3. Webhooks arriving during a database outage depend on the sender retrying.
4. Single database, single worker process: no high availability.
5. Rate limiter is in memory (per API process).
6. Tokens for the dashboard are long-lived static tokens; no login flow.
7. Injection and rule checks are regular expressions; a real model needs an adversarial test set.
8. No metrics exporter (Prometheus) yet; metrics are read from Postgres.

## Backup and restore plan (target for a real deployment)
- Nightly full dump + continuous WAL archiving to object storage in a different provider or region; 30 daily, 12 monthly copies.
- Files bucket: versioning on, replicated copy.
- Config and agent definitions: in git.
- Weekly automatic restore test into a scratch instance (the script exists) with an alert on mismatch.
- Targets to agree with the owner: lose at most 5 minutes of data, be back within 1 hour. Not yet measured at production size.
