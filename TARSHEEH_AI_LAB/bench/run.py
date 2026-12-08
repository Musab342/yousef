"""Performance and failure-injection benchmarks for the lab platform.

IMPORTANT: the model behind these runs is local-sim, a deterministic simulator with a fixed
latency (set below). The numbers measure the PLATFORM (queue, database, retries, recovery),
not a language model. Real model latency must be measured on a GPU server."""
from __future__ import annotations
import json, os, random, signal, statistics, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
import httpx, psutil
from tlab import config, db
from tlab.sim import store, synth

LAB = str(config.LAB); API = f"http://127.0.0.1:{config.API_PORT}"; SIM = f"http://127.0.0.1:{config.MODEL_PORT}"
ENV = {"LAB_WORKERS": "16", "LAB_LEASE_S": "20", "LAB_MODEL_TIMEOUT_S": "8", "LAB_INFRA_RETRY_S": "2", "LAB_BUDGET_SCALE": "100"}
SIM_LAT = {"latency_ms": 150, "jitter_ms": 100}
NO_APPROVAL = ["باقة الانطلاقة", "الباقة الاحترافية", "الباقة الشاملة", "باقة السيرة وخطاب التقديم", "باقة لينكدإن"]
W = [20, 15, 45, 8, 6]
TERMINAL = ("delivered", "failed", "rejected")
_seq = [int(time.time()) % 100_000 * 10_000]


def sh(*a):
    subprocess.run([LAB + "/lab.sh", *a], check=False, capture_output=True, env={**os.environ, **ENV})


def pid(name):
    try:
        return int(open(f"{LAB}/var/run/{name}.pid").read())
    except Exception:
        return None


def Q(sql, params=None, tries=60):
    for _ in range(tries):
        try:
            return db.q(sql, params)
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("database unreachable")


def sim(**s):
    httpx.post(SIM + "/admin/state", json=s, timeout=5, trust_env=False)


def fresh():
    sh("worker-stop"); sh("up")
    subprocess.run([LAB + "/.venv/bin/python", "-m", "tlab.cli", "reset"], check=True, capture_output=True, env={**os.environ, "PYTHONPATH": LAB})
    sh("worker-stop"); sh("worker-start"); time.sleep(1.5)
    sim(down=False, hang=False, fail_rate=0, bad_json_rate=0, inject_promise=False, **SIM_LAT)


def events(n, rng, products=NO_APPROVAL, weights=W):
    out = []
    for _ in range(n):
        _seq[0] += 1
        out.append(synth.order_event(_seq[0], rng, product=rng.choices(products, weights=weights)[0]))
    return out


def post_all(evs, threads=32):
    with httpx.Client(trust_env=False) as c, ThreadPoolExecutor(threads) as ex:
        def one(e):
            try:
                return store.send(e, c).status_code
            except Exception:
                return 0
        return list(ex.map(one, evs))


def wait_done(n, timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = {x["status"]: x["n"] for x in Q("SELECT status, count(*) AS n FROM orders GROUP BY status")}
        if sum(r.get(s, 0) for s in TERMINAL) >= n:
            return r
        time.sleep(0.25)
    return {x["status"]: x["n"] for x in Q("SELECT status, count(*) AS n FROM orders GROUP BY status")} | {"TIMEOUT": 1}


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True); self.cpu = []; self.ram = []; self.go = True
    def run(self):
        while self.go:
            self.cpu.append(psutil.cpu_percent(interval=0.5)); self.ram.append(psutil.virtual_memory().used / 2**30)
    def stop(self):
        self.go = False; self.join()
        return {"cpu_pct_mean": round(statistics.mean(self.cpu), 1), "cpu_pct_peak": max(self.cpu), "ram_gb_peak": round(max(self.ram), 2), "gpu": "none on this machine"}


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 2) if xs else None


def stats(wall):
    lat = [float(r["s"]) for r in Q("SELECT extract(epoch FROM finished_at-created_at) AS s FROM orders WHERE status='delivered'")]
    st = {r["status"]: r["n"] for r in Q("SELECT status, count(*) AS n FROM orders GROUP BY status")}
    n = sum(st.values())
    t = Q("SELECT count(*) AS n, count(*) FILTER (WHERE status='dead') AS dead, COALESCE(sum(attempts),0) AS attempts FROM tasks")[0]
    l = Q("SELECT count(*) AS n, count(*) FILTER (WHERE status='error') AS err, COALESCE(sum(in_tok+out_tok),0) AS tok, count(*) FILTER (WHERE external) AS ext FROM llm_calls")[0]
    step = Q("SELECT round(avg(extract(epoch FROM finished_at-started_at))::numeric,3) AS s FROM tasks WHERE status='succeeded'")[0]["s"]
    dup = Q("SELECT count(*) AS n FROM (SELECT order_id FROM outbox WHERE channel='whatsapp_mock' GROUP BY order_id HAVING count(*)>1) x")[0]["n"]
    return {"orders": n, "by_status": st, "success_rate": round(st.get("delivered", 0) / n, 4) if n else None, "error_rate": round(st.get("failed", 0) / n, 4) if n else None,
            "order_latency_s": {"mean": round(statistics.mean(lat), 2) if lat else None, "p50": pct(lat, 50), "p95": pct(lat, 95), "p99": pct(lat, 99), "max": round(max(lat), 2) if lat else None},
            "wall_s": round(wall, 2), "throughput_orders_per_min": round(st.get("delivered", 0) / wall * 60, 1) if wall else None, "tasks": t["n"], "tasks_per_s": round(t["n"] / wall, 1) if wall else None,
            "dead_tasks": t["dead"], "task_attempts": int(t["attempts"]), "mean_step_s": float(step) if step is not None else None,
            "llm_calls": l["n"], "llm_errors": l["err"], "llm_tokens": int(l["tok"]), "external_calls": l["ext"], "duplicate_customer_messages": dup,
            "messages_sent_mock": Q("SELECT count(*) AS n FROM outbox WHERE channel='whatsapp_mock'")[0]["n"]}


def save(suite, name, data):
    data = {"model": "local-sim (SIMULATED, not a language model)", "sim_latency_ms": f"{SIM_LAT['latency_ms']}+U(0,{SIM_LAT['jitter_ms']})", "worker_threads": ENV["LAB_WORKERS"],
            "host": f"{psutil.cpu_count()} vCPU, {round(psutil.virtual_memory().total / 2**30)} GB RAM, no GPU", **data}
    Q("INSERT INTO bench_results (suite, name, data) VALUES (%s,%s,%s)", (suite, name, db.J(data)))
    os.makedirs(f"{LAB}/docs/results", exist_ok=True)
    path = f"{LAB}/docs/results/{suite}.json"
    allr = json.load(open(path)) if os.path.exists(path) else {}
    allr[name] = data; json.dump(allr, open(path, "w"), ensure_ascii=False, indent=1)
    print(suite, name, json.dumps({k: v for k, v in data.items() if k not in ("model", "host")}, ensure_ascii=False)[:900], flush=True)


# ------------------------------------------------------------------ load
def load():
    keep = {}
    for n in (10, 25, 50, 100):
        fresh(); rng = random.Random(n); s = Sampler(); s.start(); t0 = time.time()
        codes = post_all(events(n, rng)); wait_done(n); wall = time.time() - t0
        keep[n] = {**stats(wall), "resources": s.stop(), "webhook_non_200": sum(c != 200 for c in codes)}
    return keep


def month():
    fresh(); rng = random.Random(2026); n = 1000; rate = 5.0
    prods = NO_APPROVAL + ["نقدّم عنك على 250 جهة عمل"]; w = W + [6]
    stop = threading.Event()
    def approver():   # stands in for the human operator clicking Approve, through the real API
        h = {"authorization": "Bearer " + (config.SECRETS / "token_operator").read_text().strip()}
        while not stop.is_set():
            try:
                for a in httpx.get(API + "/api/approvals", headers=h, timeout=10, trust_env=False).json():
                    if a["status"] == "pending":
                        httpx.post(f"{API}/api/approvals/{a['id']}/approve", headers=h, timeout=10, trust_env=False)
            except Exception:
                pass
            stop.wait(1.0)
    threading.Thread(target=approver, daemon=True).start()
    size0 = Q("SELECT pg_database_size(current_database()) AS b")[0]["b"]
    s = Sampler(); s.start(); t0 = time.time(); bad = 0
    with httpx.Client(trust_env=False) as c, ThreadPoolExecutor(16) as ex:
        futs = []
        for e in events(n, rng, prods, w):
            futs.append(ex.submit(lambda e=e: store.send(e, c).status_code)); time.sleep(rng.expovariate(rate))
        bad = sum(f.result() != 200 for f in futs)
    arrive = time.time() - t0
    wait_done(n, timeout=1500); wall = time.time() - t0; stop.set()
    size1 = Q("SELECT pg_database_size(current_database()) AS b")[0]["b"]
    return {**stats(wall), "resources": s.stop(), "webhook_non_200": bad, "arrival_window_s": round(arrive, 1), "arrival_rate_per_s": rate,
            "note": "1,000 orders (one month at the business target) compressed into the arrival window; in production they arrive over 30 days (about 1.4 per hour)",
            "approvals": {r["status"]: r["n"] for r in Q("SELECT status, count(*) AS n FROM approvals GROUP BY status")},
            "db_growth_mb": round((size1 - size0) / 2**20, 1), "db_kb_per_order": round((size1 - size0) / 1024 / n, 1)}


def spike():
    fresh(); rng = random.Random(77); s = Sampler(); s.start(); t0 = time.time()
    for e in events(30, rng):
        store.send(e); time.sleep(1.0)
    wait_done(30); base = stats(time.time() - t0)
    t1 = time.time(); codes = post_all(events(300, rng), threads=64); accepted = time.time() - t1
    wait_done(330); wall = time.time() - t1
    lat = [float(r["s"]) for r in Q("SELECT extract(epoch FROM finished_at-created_at) AS s FROM orders WHERE status='delivered' AND id>30")]
    return {"baseline_1_per_s": {"order_latency_s": base["order_latency_s"]}, "spike_orders": 300, "webhook_accept_s": round(accepted, 2), "webhook_non_200": sum(c != 200 for c in codes),
            "drain_s": round(wall, 2), "spike_latency_s": {"mean": round(statistics.mean(lat), 2), "p95": pct(lat, 95), "p99": pct(lat, 99)}, "final": stats(wall), "resources": s.stop()}


# ------------------------------------------------------------------ chaos
def chaos():
    out = {}
    # 1. primary model down
    fresh(); rng = random.Random(1); t0 = time.time(); post_all(events(30, rng)); time.sleep(2); sim(down=True); time.sleep(15)
    mid = {r["status"]: r["n"] for r in Q("SELECT status, count(*) AS n FROM orders GROUP BY status")}
    sim(down=False); t1 = time.time(); wait_done(30, 300)
    out["model_down_15s"] = {"during_outage": mid, "recovery_s_after_model_back": round(time.time() - t1, 2), **stats(time.time() - t0),
                             "alerts": [r["kind"] for r in Q("SELECT DISTINCT kind FROM alerts")]}
    save("chaos", "model_down_15s", out["model_down_15s"])

    # 2. database down
    fresh(); rng = random.Random(2); t0 = time.time(); evs = events(30, rng); post_all(evs); time.sleep(2); sh("pg-stop")
    late = events(10, rng); codes_down = post_all(late); time.sleep(10)
    t1 = time.time(); sh("pg-start")
    first = None
    base_done = None
    while time.time() - t1 < 120:
        try:
            n = db.q("SELECT count(*) AS n FROM tasks WHERE status='succeeded' AND finished_at > now() - interval '1 second'")[0]["n"]
            if n:
                first = time.time() - t1; break
        except Exception:
            pass
        time.sleep(0.1)
    codes_retry = post_all(late)           # the store retries the webhooks that were refused
    wait_done(40, 400)
    out["database_down_12s"] = {"webhooks_during_outage": {str(c): codes_down.count(c) for c in set(codes_down)}, "webhooks_after_retry": {str(c): codes_retry.count(c) for c in set(codes_retry)},
                                "first_task_success_s_after_db_back": round(first, 2) if first else None, "all_done_s_after_db_back": round(time.time() - t1, 2), **stats(time.time() - t0)}
    save("chaos", "database_down_12s", out["database_down_12s"])

    # 3. network partition worker <-> model (model process frozen: connections hang)
    fresh(); rng = random.Random(3); t0 = time.time(); post_all(events(30, rng)); time.sleep(2); os.kill(pid("model"), signal.SIGSTOP); time.sleep(15)
    os.kill(pid("model"), signal.SIGCONT); t1 = time.time(); wait_done(30, 400)
    out["partition_15s"] = {"recovery_s_after_heal": round(time.time() - t1, 2), **stats(time.time() - t0), "model_timeout_s": ENV["LAB_MODEL_TIMEOUT_S"]}
    save("chaos", "partition_15s", out["partition_15s"])

    # 4. whole server restart (hard kill of every service, database included)
    fresh(); rng = random.Random(4); t0 = time.time(); post_all(events(40, rng)); time.sleep(2.5)
    before = {r["status"]: r["n"] for r in Q("SELECT status, count(*) AS n FROM tasks GROUP BY status")}
    for n in ("worker", "api", "model"):
        p = pid(n)
        if p:
            try: os.kill(p, signal.SIGKILL)
            except ProcessLookupError: pass
        try: os.remove(f"{LAB}/var/run/{n}.pid")
        except FileNotFoundError: pass
    sh("pg-kill"); time.sleep(3)
    t1 = time.time(); sh("up"); up = time.time() - t1
    sim(**SIM_LAT); wait_done(40, 400)
    out["server_restart"] = {"tasks_at_kill": before, "services_up_s": round(up, 2), "all_done_s_after_restart": round(time.time() - t1, 2), "lease_s": ENV["LAB_LEASE_S"], **stats(time.time() - t0)}
    save("chaos", "server_restart", out["server_restart"])

    # 5. duplicate webhook delivery (each event delivered 3 times, concurrently)
    fresh(); rng = random.Random(5); t0 = time.time(); evs = events(50, rng); codes = post_all(evs * 3, threads=48); wait_done(50, 300)
    out["duplicate_webhooks_x3"] = {"webhooks_sent": 150, "non_200": sum(c != 200 for c in codes), "orders_created": Q("SELECT count(*) AS n FROM orders")[0]["n"], **stats(time.time() - t0)}
    save("chaos", "duplicate_webhooks_x3", out["duplicate_webhooks_x3"])

    # 6. agent crash mid-task (worker process dies hard inside a step; a supervisor restarts it)
    fresh(); rng = random.Random(6)
    Q("INSERT INTO settings (key, value) VALUES ('chaos', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (db.J({"crash_on_step": "write_ar", "remaining": 1}),))
    t0 = time.time(); post_all(events(20, rng))
    died = None
    while time.time() - t0 < 60:
        if not psutil.pid_exists(pid("worker") or 0) or psutil.Process(pid("worker")).status() == psutil.STATUS_ZOMBIE:
            died = time.time() - t0; break
        time.sleep(0.05)
    stuck = Q("SELECT count(*) AS n FROM tasks WHERE status='running'")[0]["n"]
    try: os.remove(f"{LAB}/var/run/worker.pid")
    except FileNotFoundError: pass
    t1 = time.time(); sh("worker-start"); wait_done(20, 300)
    crashed = Q("SELECT step, attempts FROM tasks WHERE attempts > 1 ORDER BY attempts DESC LIMIT 5")
    out["agent_crash_mid_task"] = {"worker_died_after_s": round(died, 2) if died else None, "tasks_left_running_at_crash": stuck, "all_done_s_after_worker_restart": round(time.time() - t1, 2),
                                   "tasks_rerun": [dict(r) for r in crashed], "lease_s": ENV["LAB_LEASE_S"], **stats(time.time() - t0)}
    save("chaos", "agent_crash_mid_task", out["agent_crash_mid_task"])
    return out


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "load":
        for n, d in load().items():
            save("load", f"concurrent_{n}", d)
    elif what == "month":
        save("load", "month_1000_orders", month())
    elif what == "spike":
        save("load", "spike_300", spike())
    elif what == "chaos":
        chaos()
    db.close()
