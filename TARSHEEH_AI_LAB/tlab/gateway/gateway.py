"""Model gateway. Agents call complete(task_type, messages); the gateway picks the model from
config/models.yaml, enforces budgets and the external-fallback policy, retries, trips a circuit
breaker on a failing provider, and logs every attempt (latency, tokens, cost, fallback)."""
from __future__ import annotations
import os, threading, time
from typing import Any
import httpx
from .. import config, db
from ..security import egress


class GatewayError(RuntimeError):
    pass


class BudgetExceeded(GatewayError):
    pass


class AllProvidersFailed(GatewayError):
    pass


_sems: dict[str, threading.BoundedSemaphore] = {}
_breaker: dict[str, dict] = {}          # provider -> {fails, open_until}
_lock = threading.Lock()
_settings_cache: dict[str, tuple[float, Any]] = {}
_budget_cache: dict[str, tuple[float, int]] = {}


def setting(key: str, default: Any = None, ttl: float = 2.0) -> Any:
    now = time.monotonic()
    hit = _settings_cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        r = db.one("SELECT value FROM settings WHERE key=%s", (key,))
        v = r["value"] if r else default
    except Exception:
        v = hit[1] if hit else default
    _settings_cache[key] = (now, v)
    return v


def policy() -> dict:
    return {**config.load("models").get("fallback_policy", {}), **(setting("fallback_policy", {}) or {})}


def provider_enabled(name: str) -> bool:
    base = config.load("models")["providers"][name].get("enabled", False)
    return (setting("provider_enabled", {}) or {}).get(name, base)


def _sem(name: str) -> threading.BoundedSemaphore:
    with _lock:
        if name not in _sems:
            _sems[name] = threading.BoundedSemaphore(int(config.load("models")["providers"][name].get("max_concurrency", 4)))
        return _sems[name]


def _breaker_open(name: str) -> bool:
    b = _breaker.get(name)
    return bool(b and b.get("open_until", 0) > time.monotonic())


def _breaker_record(name: str, ok: bool) -> None:
    cb = config.load("models").get("circuit_breaker", {})
    with _lock:
        b = _breaker.setdefault(name, {"fails": 0, "open_until": 0})
        if ok:
            b["fails"] = 0; b["open_until"] = 0
        else:
            b["fails"] += 1
            if b["fails"] >= int(cb.get("failures", 5)):
                b["open_until"] = time.monotonic() + float(cb.get("cooldown_s", 15)); b["fails"] = 0


def breaker_state() -> dict:
    now = time.monotonic()
    return {k: {"open": v["open_until"] > now, "fails": v["fails"]} for k, v in _breaker.items()}


def _external_spend_today() -> float:
    r = db.one("SELECT COALESCE(SUM(cost_usd),0) AS usd FROM llm_calls WHERE external AND ts >= date_trunc('day', now())")
    return float(r["usd"]) if r else 0.0


def _tokens_today(agent_id: str) -> int:
    now = time.monotonic()
    hit = _budget_cache.get(agent_id)
    if hit and now - hit[0] < 5:
        return hit[1]
    r = db.one("SELECT COALESCE(SUM(in_tok+out_tok),0) AS t FROM llm_calls WHERE agent_id=%s AND ts >= date_trunc('day', now())", (agent_id,))
    n = int(r["t"]) if r else 0
    _budget_cache[agent_id] = (now, n)
    return n


def candidates(task_type: str) -> list[dict]:
    """Ordered, policy-filtered list of models for a task type."""
    cfg = config.load("models")
    pol = policy()
    out = []
    for mname in cfg["routes"].get(task_type) or cfg["routes"]["default"]:
        m = cfg["models"][mname]; p = cfg["providers"][m["provider"]]
        if not provider_enabled(m["provider"]):
            continue
        if p.get("external"):
            if not pol.get("allow_external") or task_type not in (pol.get("allowed_task_types") or []):
                continue
            if not config.secret(p.get("secret", "")):
                continue
        out.append({"model_key": mname, **m, "provider_cfg": p})
    return out


def _log(**row: Any) -> None:
    try:
        db.q("""INSERT INTO llm_calls (agent_id, task_id, task_type, provider, model, status, attempt, latency_ms, in_tok, out_tok, cost_usd, fallback, external, simulated, error)
                VALUES (%(agent_id)s,%(task_id)s,%(task_type)s,%(provider)s,%(model)s,%(status)s,%(attempt)s,%(latency_ms)s,%(in_tok)s,%(out_tok)s,%(cost_usd)s,%(fallback)s,%(external)s,%(simulated)s,%(error)s)""", row)
    except Exception:
        pass  # a logging failure must not fail the model call


def _call_openai_compat(c: dict, messages: list[dict], max_tokens: int, timeout: float, metadata: dict) -> dict:
    p = c["provider_cfg"]
    headers = {"content-type": "application/json"}
    extra = set()
    if p.get("external"):
        headers["authorization"] = "Bearer " + (config.secret(p["secret"]) or "")
        extra = {httpx.URL(p["base_url"]).host}
    with egress.client(timeout, extra) as h:
        r = h.post(p["base_url"].rstrip("/") + "/chat/completions", headers=headers,
                   json={"model": c["name"], "messages": messages, "max_tokens": max_tokens, "temperature": 0.2, "metadata": metadata})
    if r.status_code >= 400:
        raise GatewayError(f"HTTP {r.status_code}")
    j = r.json(); u = j.get("usage") or {}
    return {"text": j["choices"][0]["message"]["content"] or "", "in_tok": int(u.get("prompt_tokens", 0)), "out_tok": int(u.get("completion_tokens", 0))}


def _call_anthropic(c: dict, messages: list[dict], max_tokens: int, timeout: float, metadata: dict) -> dict:
    p = c["provider_cfg"]
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    msgs = [m for m in messages if m["role"] != "system"]
    with egress.client(timeout, {httpx.URL(p["base_url"]).host}) as h:
        r = h.post(p["base_url"].rstrip("/") + "/v1/messages",
                   headers={"x-api-key": config.secret(p["secret"]) or "", "anthropic-version": "2023-06-01", "content-type": "application/json"},
                   json={"model": c["name"], "max_tokens": max_tokens, "system": system, "messages": msgs})
    if r.status_code >= 400:
        raise GatewayError(f"HTTP {r.status_code}")
    j = r.json(); u = j.get("usage") or {}
    return {"text": "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text"),
            "in_tok": int(u.get("input_tokens", 0)), "out_tok": int(u.get("output_tokens", 0))}


_CALLERS = {"openai_compat": _call_openai_compat, "anthropic": _call_anthropic}


def complete(task_type: str, messages: list[dict], *, agent_id: str, task_id: int | None = None, max_tokens: int = 1500,
             metadata: dict | None = None, daily_token_budget: int | None = None, only_model: str | None = None) -> dict:
    cfg = config.load("models")
    max_tokens = min(max_tokens, int(cfg["limits"]["max_tokens_per_call"]))
    budget = (daily_token_budget or int(cfg["limits"]["default_daily_tokens_per_agent"])) * float(os.environ.get("LAB_BUDGET_SCALE", "1"))
    if _tokens_today(agent_id) >= budget:
        raise BudgetExceeded(f"daily token budget reached for agent {agent_id}")
    cands = candidates(task_type)
    if only_model:
        cands = [c for c in cands if c["model_key"] == only_model]
    if not cands:
        raise AllProvidersFailed(f"no enabled, policy-allowed model for task_type={task_type}")
    rt = cfg["retry"]; errors = []
    for idx, c in enumerate(cands):
        prov = c["provider"]; p = c["provider_cfg"]
        if _breaker_open(prov):
            errors.append(f"{prov}: circuit open"); continue
        if p.get("external") and _external_spend_today() >= float(policy().get("max_external_usd_per_day", 0)):
            errors.append(f"{prov}: external daily cap reached"); continue
        for attempt in range(1, int(rt["max_attempts"]) + 1):
            t0 = time.monotonic(); err = None; res = None
            with _sem(prov):
                try:
                    res = _CALLERS[p["kind"]](c, messages, max_tokens, float(os.environ.get("LAB_MODEL_TIMEOUT_S", rt["timeout_s"])), {"agent": agent_id, "task_type": task_type, **(metadata or {})})
                except Exception as e:  # network errors, timeouts, HTTP errors, bad payloads
                    err = f"{type(e).__name__}: {str(e)[:160]}"
            ms = int((time.monotonic() - t0) * 1000)
            ok = err is None
            cost = 0.0 if not ok else (res["in_tok"] * c["usd_per_mtok_in"] + res["out_tok"] * c["usd_per_mtok_out"]) / 1e6
            _log(agent_id=agent_id, task_id=task_id, task_type=task_type, provider=prov, model=c["name"], status="ok" if ok else "error", attempt=attempt,
                 latency_ms=ms, in_tok=res["in_tok"] if ok else 0, out_tok=res["out_tok"] if ok else 0, cost_usd=cost, fallback=idx > 0,
                 external=bool(p.get("external")), simulated=bool(p.get("simulated")), error=err)
            _breaker_record(prov, ok)
            if ok:
                return {**res, "model": c["name"], "model_key": c["model_key"], "provider": prov, "latency_ms": ms, "fallback": idx > 0,
                        "external": bool(p.get("external")), "simulated": bool(p.get("simulated")), "cost_usd": cost}
            errors.append(f"{prov}#{attempt}: {err}")
            if _breaker_open(prov):
                break
            bo = rt["backoff_ms"]; time.sleep(bo[min(attempt - 1, len(bo) - 1)] / 1000)
    raise AllProvidersFailed("; ".join(errors[-4:]))
