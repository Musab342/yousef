"""Task worker. Claims tasks from PostgreSQL with FOR UPDATE SKIP LOCKED and a lease, so:
- two workers never run the same task,
- a task whose worker died is picked up again when its lease expires,
- a stopped agent's tasks simply wait, and nothing is lost on restart."""
from __future__ import annotations
import argparse, os, signal, socket, threading, time, traceback
from .. import db
from ..agents import registry
from ..agents.tools import ApprovalRequired
from ..gateway import gateway
from . import workflow

LEASE_S = int(os.environ.get("LAB_LEASE_S", "90"))
INFRA_WAIT_S = int(os.environ.get("LAB_INFRA_WAIT_S", "1800"))
INFRA_RETRY_S = float(os.environ.get("LAB_INFRA_RETRY_S", "3"))
BUDGET_RETRY_S = float(os.environ.get("LAB_BUDGET_RETRY_S", "300"))
STOP = threading.Event()

CLAIM = """
UPDATE tasks SET status='running', attempts=attempts+1, started_at=now(), lease_until=now() + make_interval(secs => %s), worker_id=%s
WHERE id = (
  SELECT t.id FROM tasks t JOIN agents a ON a.id = t.agent_id
  WHERE t.status='queued' AND t.run_after <= now() AND a.enabled
    AND NOT EXISTS (SELECT 1 FROM tasks p WHERE p.order_id=t.order_id AND p.seq < t.seq AND p.status <> 'succeeded')
  ORDER BY t.run_after, t.id FOR UPDATE OF t SKIP LOCKED LIMIT 1)
RETURNING *"""


def reap() -> None:
    """Expired leases: the worker died or was partitioned. Requeue, or dead-letter when attempts are used up."""
    dead = db.q("""UPDATE tasks SET status='dead', error=COALESCE(error,'')||' | lease expired, attempts exhausted', finished_at=now()
                   WHERE status='running' AND lease_until < now() AND attempts >= max_attempts RETURNING id, order_id, step""")
    for d in dead:
        _dead_letter(d["id"], d["order_id"], d["step"], "lease expired, attempts exhausted")
    db.q("UPDATE tasks SET status='queued', lease_until=NULL, worker_id=NULL, error='lease expired; requeued' WHERE status='running' AND lease_until < now()")


def _dead_letter(task_id: int, order_id: int, step: str, err: str) -> None:
    db.q("UPDATE orders SET status='failed', updated_at=now(), finished_at=now() WHERE id=%s", (order_id,))
    db.q("INSERT INTO alerts (level, kind, message, ref) VALUES ('error','dead_letter',%s,%s)", (f"step {step} dead-lettered: {err[:200]}", f"task:{task_id}"))


def _chaos(step: str) -> None:
    c = gateway.setting("chaos", {}, ttl=0.5) or {}
    if c.get("crash_on_step") == step and int(c.get("remaining", 0)) > 0:
        db.q("UPDATE settings SET value = jsonb_set(value, '{remaining}', to_jsonb((value->>'remaining')::int - 1)) WHERE key='chaos'")
        os._exit(137)   # simulated hard crash mid-task: no cleanup, lease left dangling on purpose


def execute(task: dict) -> None:
    order = db.one("SELECT * FROM orders WHERE id=%s", (task["order_id"],))
    customer = db.one("SELECT * FROM customers WHERE id=%s", (task["customer_id"],))
    agent = registry.get(task["agent_id"])
    try:
        _chaos(task["step"])
        out = workflow.HANDLERS[task["step"]](task, order, customer, agent)
        with db.tx() as c:
            c.execute("UPDATE tasks SET status='succeeded', output=%s, error=NULL, finished_at=now(), lease_until=NULL WHERE id=%s AND worker_id=%s", (db.J(out), task["id"], task["worker_id"]))
            left = c.execute("SELECT count(*) AS n FROM tasks WHERE order_id=%s AND status NOT IN ('succeeded','cancelled')", (task["order_id"],)).fetchone()["n"]
            if left == 0 and task["step"] != "classify":
                c.execute("UPDATE orders SET status='delivered', updated_at=now(), finished_at=now() WHERE id=%s", (task["order_id"],))
    except ApprovalRequired as e:
        with db.tx() as c:
            c.execute("UPDATE tasks SET status='waiting_approval', lease_until=NULL, error=NULL WHERE id=%s", (task["id"],))
            c.execute("INSERT INTO approvals (task_id, order_id, action, reason, payload) VALUES (%s,%s,%s,%s,%s)", (task["id"], task["order_id"], e.action, e.reason, db.J(e.payload)))
            c.execute("UPDATE orders SET status='needs_approval', updated_at=now() WHERE id=%s", (task["order_id"],))
    except gateway.AllProvidersFailed as e:
        # Infrastructure outage (model server down or unreachable), not a fault of this task: wait and retry
        # without spending the task's attempts. Give up only after INFRA_WAIT_S of continuous outage.
        err = f"model unavailable: {str(e)[:300]}"
        age = db.one("SELECT extract(epoch FROM now()-created_at) AS s FROM tasks WHERE id=%s", (task["id"],))["s"]
        if age > INFRA_WAIT_S:
            db.q("UPDATE tasks SET status='dead', error=%s, finished_at=now(), lease_until=NULL WHERE id=%s", (err, task["id"]))
            _dead_letter(task["id"], task["order_id"], task["step"], err)
        else:
            db.q("UPDATE tasks SET status='queued', attempts=GREATEST(attempts-1,0), error=%s, lease_until=NULL, run_after=now() + make_interval(secs => %s) WHERE id=%s", (err, INFRA_RETRY_S, task["id"]))
            if not db.one("SELECT 1 FROM alerts WHERE kind='model_unavailable' AND NOT resolved AND ts > now() - interval '5 minutes'"):
                db.q("INSERT INTO alerts (level, kind, message, ref) VALUES ('error','model_unavailable',%s,%s)", ("no model available for " + agent["task_type"] + "; tasks are waiting, none lost", f"task:{task['id']}"))
    except gateway.BudgetExceeded as e:
        # The agent's daily token budget is spent. Park the task (no attempt used) and alert; it continues
        # when the budget window rolls over or an admin raises the limit. Orders are delayed, not lost.
        db.q("UPDATE tasks SET status='queued', attempts=GREATEST(attempts-1,0), error=%s, lease_until=NULL, run_after=now() + make_interval(secs => %s) WHERE id=%s", (str(e)[:300], BUDGET_RETRY_S, task["id"]))
        if not db.one("SELECT 1 FROM alerts WHERE kind='budget_exceeded' AND ref=%s AND NOT resolved AND ts > now() - interval '1 hour'", (f"agent:{agent['id']}",)):
            db.q("INSERT INTO alerts (level, kind, message, ref) VALUES ('error','budget_exceeded',%s,%s)", (f"daily token budget reached for {agent['id']}; its tasks are parked", f"agent:{agent['id']}"))
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:400]}"
        backoff = agent["error_handling"].get("backoff_s", [1, 4, 10])
        if task["attempts"] >= task["max_attempts"]:
            db.q("UPDATE tasks SET status='dead', error=%s, finished_at=now(), lease_until=NULL WHERE id=%s", (err, task["id"]))
            _dead_letter(task["id"], task["order_id"], task["step"], err)
        else:
            wait = backoff[min(task["attempts"] - 1, len(backoff) - 1)] * float(os.environ.get("LAB_BACKOFF_SCALE", "1"))
            db.q("UPDATE tasks SET status='queued', error=%s, lease_until=NULL, run_after=now() + make_interval(secs => %s) WHERE id=%s", (err, wait, task["id"]))


def loop(worker_id: str) -> None:
    idle = 0.05
    while not STOP.is_set():
        try:
            task = db.one(CLAIM, (LEASE_S, worker_id))
            if not task:
                time.sleep(idle); idle = min(idle * 1.5, 0.5); continue
            idle = 0.05
            execute(task)
        except Exception:
            # database down or network trouble: keep the worker alive and retry
            time.sleep(1.0)


def reaper_loop() -> None:
    while not STOP.is_set():
        try:
            reap()
            db.q("INSERT INTO settings (key, value) VALUES ('worker_heartbeat', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()", (db.J({"pid": os.getpid()}),))
        except Exception:
            pass
        STOP.wait(2.0)


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--concurrency", type=int, default=8)
    n = ap.parse_args().concurrency
    signal.signal(signal.SIGTERM, lambda *_: STOP.set()); signal.signal(signal.SIGINT, lambda *_: STOP.set())
    base = f"{socket.gethostname()}:{os.getpid()}"
    threads = [threading.Thread(target=loop, args=(f"{base}:{i}",), daemon=True) for i in range(n)] + [threading.Thread(target=reaper_loop, daemon=True)]
    for t in threads:
        t.start()
    while not STOP.is_set():
        STOP.wait(0.5)
    for t in threads:
        t.join(timeout=5)


if __name__ == "__main__":
    main()
