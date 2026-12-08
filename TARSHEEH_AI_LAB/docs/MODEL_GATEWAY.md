# Model gateway and model choice

## What is built and tested
`tlab/gateway/gateway.py`, configured by `config/models.yaml`:
- Route by task type (classify, extract, write_en, write_ar, review, qa, chat_ar, default) to an ordered list of models.
- Retries with backoff, per-call timeout, circuit breaker per provider.
- Daily token budget per agent; when hit, the task is parked with an alert (no order is lost — found and fixed during the load test).
- Fallback policy: external providers are **off by default**; an admin can switch the policy from the dashboard, and every change is audited.
- Every call logged: agent, task, model, tokens, latency, cost, simulated or not, error.
- Switching models is a config edit + `reload`; no code change.

## What is NOT measured
No real open-source model has run. This machine has 4 CPU cores, 15 GB RAM and no GPU, and the network policy blocks the model download hosts. The provider `local-sim` is a deterministic simulator and **not a language model**; it proves the plumbing, never quality.

Therefore the model choice below is a shortlist to test, not a recommendation. License notes are from memory and are **UNVERIFIED** — read the model card before any use.

| Candidate | Size class | License (UNVERIFIED) | Why test it |
|---|---|---|---|
| Qwen 3 / Qwen 2.5 instruct | 7–32B | Apache-2.0 for most sizes (some sizes use a separate Qwen license) | Strong multilingual, good JSON and tool calling |
| ALLaM instruct (SDAIA) | 7B | Apache-2.0 (preview release) | Built for Arabic, Saudi origin |
| Jais family | 7–30B | Apache-2.0 | Arabic-first |
| Fanar | 9B class | UNKNOWN | Arabic, dialect coverage |
| SILMA | 9B | Gemma terms (commercial use allowed with conditions) | Arabic fine-tune |
| Gemma 3 | 12–27B | Gemma terms | Multilingual, efficient |
| Mistral Small 3.x | 24B | Apache-2.0 | Good instruction following |
| Llama 3.3 / 4 | 8–70B | Llama community license (commercial allowed, conditions) | Baseline |

Criteria to measure for each (harness ready in `bench/quality.py`): formal Arabic, Saudi dialect, English, faithfulness to customer facts, JSON validity, tool calling, prompt-injection resistance, latency, tokens per second, memory, cost per order.

## Expected shape of the final setup (hypothesis)
- One mid model (≈ 14–32B, 4- or 8-bit) on one 24–48 GB GPU for extract, classify, QA, chat.
- Writing tasks (English CV, Arabic CV) are where a premium model may still be needed; the gateway can route only those to an external model if the owner allows it, with a monthly cap.
- This hypothesis stands or falls on the benchmark.
