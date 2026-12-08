# Performance and failure report

**Read this first.** Every number here was measured on this machine (4 vCPU, 15 GB RAM, no GPU) with the model replaced by `local-sim`, a simulator that answers in 150–250 ms. These are **platform** numbers: queue, database, API, retries, recovery. They say nothing about a real model's speed or quality. Real-model latency, tokens per second, GPU use and cost per order are **UNKNOWN** — the hardware and the network policy here cannot run one. Raw data: `results/load.json`, `results/chaos.json`.

Setup: 16 worker threads, lease 20 s, token budgets scaled ×100 for the benchmark, synthetic customers only, external calls = 0 in every run.

## Load
| Test | Orders | Success | Mean | P95 | P99 | Throughput |
|---|---|---|---|---|---|---|
| 10 at once | 10 | 100% | 2.07 s | 2.44 s | 2.44 s | 233 / min |
| 25 at once | 25 | 100% | 3.11 s | 4.46 s | 4.49 s | 325 / min |
| 50 at once | 50 | 100% | 4.91 s | 7.12 s | 7.64 s | 378 / min |
| 100 at once | 100 | 100% | 7.87 s | 12.93 s | 13.13 s | 443 / min |
| Month simulation (1,000 orders, 5 per second, 184 s) | 1,000 | 100% | 1.80 s | 2.15 s | 2.32 s | 323 / min |
| Spike (300 at once on a 1-per-second baseline) | 330 | 100% | 19.15 s | 34.25 s | 35.55 s | drained in 37.3 s |

CPU peak ≤ 58%, RAM peak ≤ 1.1 GB. In the month run 54 orders stopped for human approval and were approved through the API; 0 duplicate customer messages.

### A failure the test found (kept in the results on purpose)
First month run: **673 of 1,000 orders failed**. The employer-list agent hit its daily token budget and the tasks were dead-lettered. First spike run: 112 failed, same cause. Fix: a budget hit now parks the task and raises an alert instead of spending retries; a test covers it. The second runs above are after the fix. Both first runs are stored as `*_run1_hit_token_budget`.

## Failure scenarios
| Scenario | Orders | Delivered | Dead tasks | Duplicate messages | Recovery |
|---|---|---|---|---|---|
| Model down 15 s | 30 | 100% | 0 | 0 | 5.0 s after model back |
| Database down ~12 s | 40 | 100% | 0 | 0 | first task 1.06 s, all done 5.63 s after DB back |
| Network partition to model 15 s | 30 | 100% | 0 | 0 | 3.77 s after heal |
| Full server hard restart | 40 | 100% | 0 | 0 | services up 1.84 s, all done 18.44 s |
| Duplicate webhooks ×3 (150 sent) | 50 | 100% | 0 | 0 | 50 orders created, not 150 |
| Agent (worker) killed mid-task | 20 | 100% | 0 | 0 | 16 tasks orphaned, all done 22.65 s after restart |

Notes:
- During the database outage the API refused incoming webhooks (7 connection errors, 2 × HTTP 500, 1 × 503). All were accepted when the sender retried. This relies on the store retrying; a small on-disk buffer in front of the API would remove that dependency. The 500s should be 503 — known, not fixed.
- Recovery after a crash is bounded by the lease (20 s in the test). Shorter lease = faster recovery, more risk of double work on slow steps.
- Crashed tasks re-run from the start of that step (attempts = 2), not from the start of the order.

## Capacity reading
1,000 orders a month ≈ 1.4 orders an hour. The platform handled 1,000 in three minutes on 4 cores. The platform is not the bottleneck; the model server will be.

## Cost per order
- Platform (CPU server only): a small server at a few tens of dollars a month ÷ 1,000 orders = cents per order. ESTIMATE, not measured.
- Model: UNKNOWN until a real model is benchmarked. See AI_COST_ANALYSIS.md for the break-even arithmetic.
