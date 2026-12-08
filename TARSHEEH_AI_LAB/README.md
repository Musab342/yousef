# TARSHEEH_AI_LAB

Isolated lab for a self-hosted agent platform. Talks to nothing outside this machine. Synthetic data only.

```
python3 -m venv .venv && .venv/bin/pip install fastapi uvicorn 'psycopg[binary]' psycopg_pool httpx pyyaml psutil pytest
./lab.sh up                    # postgres :55432, model simulator :8701, API + dashboard :8700, worker
open http://127.0.0.1:8700/    # Control Center; tokens are in var/secrets/token_<role>
.venv/bin/python -m tlab.sim.store -n 5     # send 5 signed synthetic orders
.venv/bin/python -m pytest tests -q
.venv/bin/python -m bench.run load|month|spike|chaos
.venv/bin/python -m bench.quality run sim
./lab.sh backup && ./lab.sh restore-test
./lab.sh down
```

The model provider `local-sim` is a deterministic simulator, **not a language model**. Start with `PROJECT_MASTER_PLAN.md` and `TASK_TRACKER.md`.
