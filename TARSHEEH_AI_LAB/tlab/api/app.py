"""Lab API: store webhook intake, control endpoints and the dashboard. Every /api route needs a
bearer token and is checked against the caller's role. Nothing here reaches production."""
from __future__ import annotations
import json, shutil, subprocess, threading, time
from pathlib import Path
import httpx, psutil
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from .. import config, db
from ..agents import registry
from ..gateway import gateway
from ..orchestrator import workflow
from ..security import rbac

app = FastAPI(title="Tarsheeh AI Control Center (LAB)", docs_url=None, redoc_url=None)
_buckets: dict[str, list[float]] = {}
_bl = threading.Lock()


def rate_limit(key: str, per_min: int) -> None:
    now = time.monotonic()
    with _bl:
        b = _buckets.setdefault(key, [float(per_min), now])
        b[0] = min(per_min, b[0] + (now - b[1]) * per_min / 60); b[1] = now
        if b[0] < 1:
            raise HTTPException(429, "rate limit")
        b[0] -= 1


@app.exception_handler(Exception)
async def on_error(request: Request, exc: Exception):
    if "PoolTimeout" in type(exc).__name__ or "OperationalError" in type(exc).__name__:
        return JSONResponse({"error": "database unavailable"}, status_code=503)
    return JSONResponse({"error": "internal error"}, status_code=500)


def user(authorization: str | None = Header(None)) -> dict:
    tok = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None
    u = rbac.authenticate(tok)
    if not u:
        raise HTTPException(401, "unauthorized")
    rate_limit("u:" + u["name"], 600)
    return u


def need(action: str):
    def dep(u: dict = Depends(user)) -> dict:
        if not rbac.allowed(u["role"], action):
            rbac.audit(u["name"], "denied", action)
            raise HTTPException(403, f"role {u['role']} may not {action}")
        return u
    return dep


# ------------------------------------------------------------------ intake (mock store webhook)
@app.post("/hook/store")
async def hook_store(request: Request, x_lab_signature: str | None = Header(None)):
    rate_limit("hook:" + (request.client.host if request.client else "?"), 6000)
    body = await request.body()
    if len(body) > 256_000:
        raise HTTPException(413, "too large")
    if not rbac.verify_signature(config.secret("store_webhook_secret") or "", body, x_lab_signature):
        raise HTTPException(401, "bad signature")
    try:
        return workflow.intake("store", json.loads(body))
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e)[:120])


# ------------------------------------------------------------------ read endpoints
@app.get("/api/me")
def me(u: dict = Depends(need("read"))):
    return {**u, "can": [a for a in rbac.PERMISSIONS if rbac.allowed(u["role"], a)], "env": config.ENV_NAME}


def gpu() -> dict:
    if not shutil.which("nvidia-smi"):
        return {"available": False, "note": "no GPU on this machine (nvidia-smi not found)"}
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
        return {"available": True, "gpus": [dict(zip(("name", "util_pct", "mem_used_mb", "mem_total_mb"), [x.strip() for x in l.split(",")])) for l in out.strip().splitlines()]}
    except Exception:
        return {"available": False, "note": "nvidia-smi failed"}


def services() -> dict:
    cfg = config.load("models"); out = {}
    for name, p in cfg["providers"].items():
        st = {"enabled": gateway.provider_enabled(name), "external": bool(p.get("external")), "simulated": bool(p.get("simulated")), "healthy": None}
        if st["enabled"] and not p.get("external"):
            try:
                st["healthy"] = httpx.get(p["base_url"].rsplit("/v1", 1)[0] + "/health", timeout=1.5, trust_env=False).status_code == 200
            except Exception:
                st["healthy"] = False
        out[name] = st
    hb = db.one("SELECT extract(epoch FROM now()-updated_at) AS age FROM settings WHERE key='worker_heartbeat'")
    return {"providers": out, "worker_alive": bool(hb and hb["age"] < 8), "database": True}


@app.get("/api/overview")
def overview(u: dict = Depends(need("read"))):
    return {
        "orders": {r["status"]: r["n"] for r in db.q("SELECT status, count(*) AS n FROM orders GROUP BY status")},
        "tasks": {r["status"]: r["n"] for r in db.q("SELECT status, count(*) AS n FROM tasks GROUP BY status")},
        "approvals_pending": db.one("SELECT count(*) AS n FROM approvals WHERE status='pending'")["n"],
        "alerts_open": db.one("SELECT count(*) AS n FROM alerts WHERE NOT resolved")["n"],
        "llm_24h": db.one("""SELECT count(*) AS calls, count(*) FILTER (WHERE status='error') AS errors, count(*) FILTER (WHERE fallback AND status='ok') AS fallback_calls,
                             count(*) FILTER (WHERE external) AS external_calls, COALESCE(sum(cost_usd),0)::float AS usd, COALESCE(sum(in_tok+out_tok),0) AS tokens
                             FROM llm_calls WHERE ts > now() - interval '24 hours'"""),
        "services": services(), "policy": gateway.policy(),
    }


@app.get("/api/system")
def system(u: dict = Depends(need("read"))):
    vm = psutil.virtual_memory(); du = psutil.disk_usage(str(config.LAB))
    return {"cpu_pct": psutil.cpu_percent(interval=0.2), "cpu_count": psutil.cpu_count(), "ram_used_gb": round(vm.used / 2**30, 2), "ram_total_gb": round(vm.total / 2**30, 2),
            "ram_pct": vm.percent, "disk_free_gb": round(du.free / 2**30, 1), "gpu": gpu(), "breakers": gateway.breaker_state()}


@app.get("/api/agents")
def agents(u: dict = Depends(need("read"))):
    stats = {r["agent_id"]: r for r in db.q("""SELECT agent_id, count(*) FILTER (WHERE status='running') AS running, count(*) FILTER (WHERE status='queued') AS queued,
        count(*) FILTER (WHERE status='succeeded') AS succeeded, count(*) FILTER (WHERE status='dead') AS dead, count(*) FILTER (WHERE status='waiting_approval') AS waiting FROM tasks GROUP BY agent_id""")}
    out = []
    for r in db.q("SELECT id, spec, enabled FROM agents ORDER BY id"):
        s = r["spec"]
        out.append({"id": r["id"], "name": s["name"], "name_ar": s.get("name_ar"), "description": s["description"], "goal": s["goal"], "task_type": s["task_type"], "enabled": r["enabled"],
                    "tools": s["tools"], "permissions": s["permissions"], "sensitive_actions": s.get("sensitive_actions", {}), "memory": s["memory"], "limits": s["limits"],
                    "error_handling": s["error_handling"], "evaluation": s["evaluation"], "models": [c["model_key"] for c in gateway.candidates(s["task_type"])] if s["task_type"] != "none" else [],
                    "stats": {k: v for k, v in (stats.get(r["id"]) or {}).items() if k != "agent_id"}})
    return out


@app.get("/api/agents/{agent_id}/log")
def agent_log(agent_id: str, u: dict = Depends(need("read"))):
    return {"tasks": db.q("""SELECT id, order_id, step, status, attempts, error, started_at, finished_at, output FROM tasks WHERE agent_id=%s ORDER BY id DESC LIMIT 50""", (agent_id,)),
            "llm_calls": db.q("""SELECT ts, task_id, provider, model, status, attempt, latency_ms, in_tok, out_tok, fallback, simulated, error FROM llm_calls WHERE agent_id=%s ORDER BY id DESC LIMIT 50""", (agent_id,)),
            "audit": db.q("SELECT ts, action, target, detail FROM audit_log WHERE actor=%s ORDER BY id DESC LIMIT 30", (agent_id,))}


@app.get("/api/tasks")
def tasks(status: str | None = None, limit: int = 100, u: dict = Depends(need("read"))):
    limit = max(1, min(limit, 500))
    if status:
        return db.q("SELECT id, order_id, step, agent_id, status, attempts, max_attempts, error, created_at, started_at, finished_at FROM tasks WHERE status=%s ORDER BY id DESC LIMIT %s", (status, limit))
    return db.q("SELECT id, order_id, step, agent_id, status, attempts, max_attempts, error, created_at, started_at, finished_at FROM tasks ORDER BY id DESC LIMIT %s", (limit,))


@app.get("/api/orders")
def orders(limit: int = 50, u: dict = Depends(need("read"))):
    return db.q("""SELECT o.id, o.store_order_no, o.product, o.package, o.status, jsonb_array_length(o.flags) AS flags, o.created_at, o.finished_at, c.ref AS customer,
                   (SELECT count(*) FROM tasks t WHERE t.order_id=o.id AND t.status='succeeded') AS done, (SELECT count(*) FROM tasks t WHERE t.order_id=o.id) AS total
                   FROM orders o JOIN customers c ON c.id=o.customer_id ORDER BY o.id DESC LIMIT %s""", (max(1, min(limit, 500)),))


@app.get("/api/orders/{order_id}")
def order(order_id: int, u: dict = Depends(need("read"))):
    o = db.one("SELECT o.*, c.ref AS customer FROM orders o JOIN customers c ON c.id=o.customer_id WHERE o.id=%s", (order_id,))
    if not o:
        raise HTTPException(404, "not found")
    return {"order": o, "tasks": db.q("SELECT id, seq, step, agent_id, status, attempts, error, started_at, finished_at, output FROM tasks WHERE order_id=%s ORDER BY seq", (order_id,)),
            "artifacts": db.q("SELECT kind, content, created_at FROM artifacts WHERE order_id=%s ORDER BY id", (order_id,)),
            "outbox": db.q("SELECT channel, to_ref, body, status, created_at FROM outbox WHERE order_id=%s ORDER BY id LIMIT 20", (order_id,))}


@app.get("/api/models")
def models(u: dict = Depends(need("read"))):
    cfg = config.load("models")
    stats = {(r["provider"], r["model"]): r for r in db.q("""SELECT provider, model, count(*) AS calls, count(*) FILTER (WHERE status='error') AS errors,
        round(avg(latency_ms) FILTER (WHERE status='ok')) AS mean_ms, percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE status='ok') AS p95_ms,
        round((sum(out_tok) FILTER (WHERE status='ok'))::numeric / NULLIF(sum(latency_ms) FILTER (WHERE status='ok'),0) * 1000, 1) AS out_tok_per_s,
        COALESCE(sum(cost_usd),0)::float AS usd, bool_or(simulated) AS simulated FROM llm_calls WHERE ts > now() - interval '24 hours' GROUP BY provider, model""")}
    out = []
    for key, m in cfg["models"].items():
        p = cfg["providers"][m["provider"]]
        out.append({"key": key, "provider": m["provider"], "model": m["name"], "enabled": gateway.provider_enabled(m["provider"]), "external": bool(p.get("external")),
                    "simulated": bool(p.get("simulated")), "has_secret": bool(config.secret(p["secret"])) if p.get("secret") else None,
                    "stats": {k: v for k, v in (stats.get((m["provider"], m["name"])) or {}).items() if k not in ("provider", "model")}})
    return {"models": out, "routes": cfg["routes"], "policy": gateway.policy(), "retry": cfg["retry"], "breakers": gateway.breaker_state()}


@app.get("/api/cost")
def cost(u: dict = Depends(need("read"))):
    return {"by_agent": db.q("""SELECT agent_id, count(*) AS calls, sum(in_tok) AS in_tok, sum(out_tok) AS out_tok, COALESCE(sum(cost_usd),0)::float AS usd FROM llm_calls GROUP BY agent_id ORDER BY usd DESC, calls DESC"""),
            "per_order": db.one("""SELECT count(*) AS orders, COALESCE(avg(usd),0)::float AS avg_usd, COALESCE(avg(tok),0)::float AS avg_tokens FROM (
                SELECT t.order_id, sum(l.cost_usd) AS usd, sum(l.in_tok+l.out_tok) AS tok FROM llm_calls l JOIN tasks t ON t.id=l.task_id GROUP BY t.order_id) x"""),
            "fallback": db.one("SELECT count(*) FILTER (WHERE fallback AND status='ok') AS fallback_calls, count(*) FILTER (WHERE external) AS external_calls, COALESCE(sum(cost_usd) FILTER (WHERE external),0)::float AS external_usd FROM llm_calls"),
            "note": "Local and simulated models are priced at 0 per token here; their real cost is the server rent, shown in docs/AI_COST_ANALYSIS.md."}


@app.get("/api/alerts")
def alerts(u: dict = Depends(need("read"))):
    return db.q("SELECT id, ts, level, kind, message, ref, resolved FROM alerts ORDER BY id DESC LIMIT 100")


@app.get("/api/approvals")
def approvals(u: dict = Depends(need("read"))):
    return db.q("""SELECT a.id, a.order_id, a.task_id, a.action, a.reason, a.payload, a.status, a.decided_by, a.created_at, t.agent_id, t.step
                   FROM approvals a JOIN tasks t ON t.id=a.task_id ORDER BY (a.status='pending') DESC, a.id DESC LIMIT 100""")


@app.get("/api/permissions")
def permissions(u: dict = Depends(need("read"))):
    return {"roles": {a: r for a, r in rbac.PERMISSIONS.items()}, "users": db.q("SELECT name, role, created_at FROM users ORDER BY id"),
            "agents": [{"id": r["id"], "tools": r["spec"]["tools"], "data": r["spec"]["permissions"].get("data"), "actions": r["spec"]["permissions"].get("actions"),
                        "sensitive_actions": r["spec"].get("sensitive_actions", {}), "memory": r["spec"]["memory"]} for r in db.q("SELECT id, spec FROM agents ORDER BY id")],
            "locked_rules": registry.locked_rules()}


@app.get("/api/audit")
def audit(u: dict = Depends(need("read"))):
    return db.q("SELECT ts, actor, action, target, detail FROM audit_log ORDER BY id DESC LIMIT 200")


@app.get("/api/outbox")
def outbox(u: dict = Depends(need("read"))):
    return db.q("SELECT id, channel, to_ref, order_id, status, created_at FROM outbox ORDER BY id DESC LIMIT 100")


@app.get("/api/bench")
def bench(u: dict = Depends(need("read"))):
    return db.q("SELECT DISTINCT ON (suite, name) suite, name, ts, data FROM bench_results ORDER BY suite, name, id DESC")


# ------------------------------------------------------------------ control endpoints
@app.post("/api/agents/{agent_id}/{verb}")
def toggle(agent_id: str, verb: str, u: dict = Depends(need("toggle_agent"))):
    if verb not in ("start", "stop"):
        raise HTTPException(404, "unknown")
    if not db.q("UPDATE agents SET enabled=%s, updated_at=now() WHERE id=%s RETURNING id", (verb == "start", agent_id)):
        raise HTTPException(404, "no such agent")
    rbac.audit(u["name"], "agent_" + verb, agent_id)
    return {"ok": True, "enabled": verb == "start"}


@app.post("/api/approvals/{approval_id}/{verb}")
def decide(approval_id: int, verb: str, u: dict = Depends(need("approve"))):
    if verb not in ("approve", "reject"):
        raise HTTPException(404, "unknown")
    return workflow.decide_approval(approval_id, verb == "approve", u["name"])


@app.post("/api/tasks/{task_id}/retry")
def retry(task_id: int, u: dict = Depends(need("retry_task"))):
    r = db.q("UPDATE tasks SET status='queued', attempts=0, error=NULL, run_after=now(), finished_at=NULL WHERE id=%s AND status='dead' RETURNING order_id", (task_id,))
    if not r:
        raise HTTPException(409, "task is not dead-lettered")
    db.q("UPDATE orders SET status='running', finished_at=NULL WHERE id=%s", (r[0]["order_id"],))
    rbac.audit(u["name"], "task_retry", f"task:{task_id}")
    return {"ok": True}


@app.post("/api/alerts/{alert_id}/resolve")
def resolve(alert_id: int, u: dict = Depends(need("approve"))):
    db.q("UPDATE alerts SET resolved=true WHERE id=%s", (alert_id,))
    rbac.audit(u["name"], "alert_resolved", f"alert:{alert_id}")
    return {"ok": True}


@app.post("/api/policy/fallback")
async def set_policy(request: Request, u: dict = Depends(need("change_policy"))):
    b = await request.json()
    val = {"allow_external": bool(b.get("allow_external")), "allowed_task_types": [str(x) for x in b.get("allowed_task_types", [])][:20],
           "max_external_usd_per_day": max(0.0, min(float(b.get("max_external_usd_per_day", 0)), 100.0))}
    db.q("INSERT INTO settings (key, value) VALUES ('fallback_policy', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()", (db.J(val),))
    rbac.audit(u["name"], "fallback_policy_changed", None, val)
    return {"ok": True, "policy": gateway.policy()}


@app.post("/api/gateway/reload")
def reload_cfg(u: dict = Depends(need("reload_config"))):
    config.reload(); rbac.audit(u["name"], "config_reload")
    return {"ok": True, "note": "reloads this API process; restart the worker to apply there"}


@app.post("/api/compare")
async def compare(request: Request, u: dict = Depends(need("compare_models"))):
    b = await request.json()
    task_type = str(b.get("task_type", "default")); prompt = str(b.get("prompt", ""))[:6000]
    cfg = config.load("models"); out = []
    for key in cfg["routes"].get(task_type, cfg["routes"]["default"]):
        m = cfg["models"][key]; p = cfg["providers"][m["provider"]]
        if key not in [c["model_key"] for c in gateway.candidates(task_type)]:
            out.append({"model": key, "active": False, "reason": "provider disabled" if not gateway.provider_enabled(m["provider"]) else "blocked by fallback policy or missing lab key"}); continue
        try:
            r = gateway.complete(task_type, [{"role": "user", "content": prompt}], agent_id="compare", only_model=key, max_tokens=800)
            out.append({"model": key, "active": True, "simulated": r["simulated"], "latency_ms": r["latency_ms"], "out_tok": r["out_tok"], "text": r["text"][:4000]})
        except Exception as e:
            out.append({"model": key, "active": True, "error": str(e)[:200]})
    rbac.audit(u["name"], "compare_models", task_type)
    return out


@app.get("/health")
def health():
    return {"ok": db.healthy(), "env": config.ENV_NAME}


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return (Path(__file__).parent / "dashboard.html").read_text(encoding="utf-8")
