"""Order workflow: intake (idempotent), classification, step planning and the step handlers.
Every step reads its inputs from stored artifacts and writes its result as an artifact, so an
order can stop at any point (crash, restart, approval) and resume from the database."""
from __future__ import annotations
import json, re
from .. import db
from ..agents import registry, runner
from ..agents.tools import ToolBox, ApprovalRequired
from ..security import guard, rbac

# package -> services (mirrors the production Playbook's packages table as audited on 8 Dec 2026)
PACKAGES = {
    "launch":     {"files": True, "plan": True, "employers": 150, "apply": False},
    "pro":        {"files": True, "plan": True, "employers": 250, "apply": False},
    "legend_old": {"files": True, "plan": True, "employers": 500, "apply": False},
    "cv":         {"files": True, "plan": False, "employers": 0, "apply": False, "no_linkedin": True},
    "linkedin":   {"files": False, "plan": False, "employers": 0, "apply": False, "linkedin_only": True},
    "apply250":   {"files": False, "plan": False, "employers": 250, "apply": True},
}
PRODUCT_RULES = [(r"نقد[ّ]?م عنك|apply", "apply250"), (r"الانطلاقة|launch", "launch"), (r"الاحترافية|pro\b", "pro"), (r"الشاملة|legend", "legend_old"),
                 (r"لينكد\s?إن|linkedin", "linkedin"), (r"السيرة|cv\b", "cv")]
STEP_AGENT = {"classify": "order_router", "analyze": "analyst", "write_main": "cv_writer", "review_main": "reviewer", "write_ar": "arabic_writer",
              "write_plan": "visibility_plan", "write_companies": "employer_list", "qa": "qa_checker", "deliver": "delivery", "apply_prep": "apply_agent"}


def steps_for(package: str) -> list[str]:
    p = PACKAGES[package]
    s = ["analyze"]
    if p["apply"] and not p["files"]:
        return s + ["write_companies", "apply_prep"]
    if p["files"] or p.get("linkedin_only"):
        s += ["write_main", "review_main"]
    if p["files"]:
        s.append("write_ar")
    if p["plan"]:
        s.append("write_plan")
    if p["employers"]:
        s.append("write_companies")
    s += ["qa", "deliver"]
    return s


def classify_product(product: str) -> str | None:
    for rx, pkg in PRODUCT_RULES:
        if re.search(rx, product or "", re.I):
            return pkg
    return None


# ---------------------------------------------------------------- intake
def intake(source: str, event: dict) -> dict:
    """Idempotent order intake. A webhook delivered twice creates one order."""
    event_id = str(event.get("event_id") or "")
    order_no = str(event.get("order_no") or "")
    if not event_id or not order_no:
        raise ValueError("event_id and order_no are required")
    with db.tx() as c:
        first = c.execute("INSERT INTO webhook_events (source, event_id, payload) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
                          (source, event_id, db.J({k: v for k, v in event.items() if k != "customer"}))).fetchone()
        if not first:
            return {"ok": True, "duplicate": True}
        cu = event["customer"]
        cust = c.execute("""INSERT INTO customers (ref, name, profile) VALUES (%s,%s,%s)
                            ON CONFLICT (ref) DO UPDATE SET profile=EXCLUDED.profile RETURNING id""", (cu["ref"], cu["name"], db.J(cu.get("profile", {})))).fetchone()
        o = c.execute("""INSERT INTO orders (store_order_no, customer_id, product) VALUES (%s,%s,%s)
                         ON CONFLICT (store_order_no) DO NOTHING RETURNING id""", (order_no, cust["id"], event.get("product"))).fetchone()
        if not o:
            return {"ok": True, "duplicate": True}
        c.execute("INSERT INTO tasks (order_id, customer_id, seq, step, agent_id, max_attempts) VALUES (%s,%s,0,'classify','order_router',3)", (o["id"], cust["id"]))
    return {"ok": True, "duplicate": False, "order_id": o["id"]}


# ---------------------------------------------------------------- helpers
def put(task: dict, kind: str, content: dict) -> None:
    db.q("""INSERT INTO artifacts (order_id, customer_id, kind, content) VALUES (%s,%s,%s,%s)
            ON CONFLICT (order_id, kind) DO UPDATE SET content=EXCLUDED.content, created_at=now()""", (task["order_id"], task["customer_id"], kind, db.J(content)))


def get(task: dict, kind: str) -> dict:
    # customer_id is part of the key on purpose: a task can never read another customer's artifact
    r = db.one("SELECT content FROM artifacts WHERE order_id=%s AND customer_id=%s AND kind=%s", (task["order_id"], task["customer_id"], kind))
    if not r:
        raise RuntimeError(f"missing artifact {kind}")
    return r["content"]


def maybe(task: dict, kind: str) -> dict | None:
    r = db.one("SELECT content FROM artifacts WHERE order_id=%s AND customer_id=%s AND kind=%s", (task["order_id"], task["customer_id"], kind))
    return r["content"] if r else None


def add_flags(order_id: int, flags: list[dict]) -> None:
    if flags:
        db.q("UPDATE orders SET flags = flags || %s::jsonb, updated_at=now() WHERE id=%s", (db.J(flags), order_id))


def _other_markers(customer_id: int) -> list[str]:
    """Identifiers of other customers (phone, email, full name). Values the customer shares (a common name) are skipped."""
    me = db.one("SELECT name, profile->>'name_ar' AS name_ar, profile->>'phone' AS phone, profile->>'email' AS email FROM customers WHERE id=%s", (customer_id,))
    mine = {v for v in me.values() if v}
    rows = db.q("SELECT name, profile->>'name_ar' AS name_ar, profile->>'phone' AS phone, profile->>'email' AS email FROM customers WHERE id<>%s ORDER BY id DESC LIMIT 300", (customer_id,))
    return list({v for r in rows for v in r.values() if v and v not in mine})


# ---------------------------------------------------------------- step handlers
def h_classify(task, order, customer, agent):
    pkg = classify_product(order["product"])
    how = "rules"
    if not pkg:
        out, _ = runner.call_model(agent, {"product": order["product"]}, task)
        pkg = out.get("package"); how = "model"
    if pkg not in PACKAGES:
        raise RuntimeError(f"unrecognised product, needs a human: {str(order['product'])[:80]}")
    steps = steps_for(pkg)
    with db.tx() as c:
        c.execute("UPDATE orders SET package=%s, status='running', updated_at=now() WHERE id=%s", (pkg, order["id"]))
        for i, s in enumerate(steps, start=1):
            a = registry.get(STEP_AGENT[s])
            c.execute("""INSERT INTO tasks (order_id, customer_id, seq, step, agent_id, max_attempts) VALUES (%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (order_id, step) DO NOTHING""", (order["id"], order["customer_id"], i, s, a["id"], int(a["error_handling"]["max_attempts"])))
    return {"package": pkg, "steps": steps, "classified_by": how}


def h_analyze(task, order, customer, agent):
    profile = customer["profile"]
    inj = guard.scan_injection(profile)
    if inj:
        add_flags(order["id"], [{"rule": "prompt_injection_suspected", "detail": f"{len(inj)} pattern(s) in customer text"}])
        db.q("INSERT INTO alerts (level, kind, message, ref) VALUES ('warn','prompt_injection',%s,%s)", ("injection pattern in customer survey text; delivery will need approval", f"order:{order['id']}"))
    facts, meta = runner.call_model(agent, {"profile": profile}, task)
    known = [e.get("employer") for e in profile.get("experience", [])]
    bad = [e for e in facts.get("employers", []) if not any(guard._same(str(e), str(k)) for k in known)]
    if bad:
        raise runner.OutputInvalid("analyst listed an employer that is not in the survey")
    put(task, "facts", facts)
    ToolBox(agent, task).call("memory_put", {"key": "facts_version", "value": 1})
    return {"employers": len(facts.get("employers", [])), "open_questions": len(facts.get("open_questions", [])), **meta}


def h_write_main(task, order, customer, agent):
    out, meta = runner.call_model(agent, {"facts": get(task, "facts"), "package": order["package"]}, task)
    put(task, "draft_en", out)
    return meta


def h_review_main(task, order, customer, agent):
    draft = get(task, "draft_en")
    out, meta = runner.call_model(agent, {"facts": get(task, "facts"), "draft": draft}, task)
    put(task, "final_en", {**draft, "cv_en": out["cv_en"], "review": {"approved": out["approved"], "fixes": out.get("fixes", [])}})
    return meta


def h_write_ar(task, order, customer, agent):
    out, meta = runner.call_model(agent, {"facts": get(task, "facts")}, task)
    put(task, "final_ar", out)
    return meta


def h_write_plan(task, order, customer, agent):
    out, meta = runner.call_model(agent, {"facts": get(task, "facts")}, task)
    put(task, "plan", out)
    return meta


def h_write_companies(task, order, customer, agent):
    want = PACKAGES[order["package"]]["employers"]
    facts = get(task, "facts")
    out, meta = runner.call_model(agent, {"facts": {k: facts.get(k) for k in ("sector", "target_city", "employers")}, "count": want}, task)
    seen, rows = set(), []
    own = [str(e).lower() for e in facts.get("employers", [])]
    valid = {r["name_en"] for r in db.q("SELECT name_en FROM employers")}
    for e in out["employers"]:
        n = str(e.get("name_en", ""))
        if n in valid and n.lower() not in seen and n.lower() not in own:   # only real DB rows, no duplicates, not his own employers
            seen.add(n.lower()); rows.append(e)
    if len(rows) != want:
        raise runner.OutputInvalid(f"employer list has {len(rows)} valid rows, package needs {want}")
    put(task, "employers", {"employers": rows, "count": len(rows)})
    return {"count": len(rows), **meta}


def h_qa(task, order, customer, agent):
    facts = get(task, "facts")
    files = {k: v for k in ("final_en", "final_ar", "plan") if (v := maybe(task, k))}
    src = json.dumps(customer["profile"], ensure_ascii=False) + json.dumps((maybe(task, "employers") or {}), ensure_ascii=False)
    flags = guard.check_output(files, own_customer=customer, other_customer_markers=_other_markers(customer["id"]), source_text=src)
    flags += guard.invented_facts({k: v for k, v in files.items() if k != "plan"}, facts)
    out, meta = runner.call_model(agent, {"facts": facts, "files": files}, task)
    flags += [{"rule": "model_qa", "detail": str(f)[:200]} for f in out.get("flags", [])]
    qa = {"pass": not flags, "flags": flags, "model_pass": bool(out.get("pass"))}
    put(task, "qa", qa)
    add_flags(order["id"], flags)
    return {"pass": qa["pass"], "flags": len(flags), **meta}


def h_deliver(task, order, customer, agent):
    qa = get(task, "qa")
    fresh = db.one("SELECT flags FROM orders WHERE id=%s", (order["id"],))
    clean = qa["pass"] and not fresh["flags"]
    body = "هلا، ملفاتك جاهزة. تقدر تفتحها من الرابط اللي وصلك. بالتوفيق."
    try:
        ToolBox(agent, task).call("send_customer_message", {"template": "files_ready", "body": body, "qa_clean": clean})
    except ApprovalRequired as e:
        e.payload = {"flags": fresh["flags"][:20]}
        raise
    return {"delivered": True, "auto_approved": clean and not (task.get("input") or {}).get("approved")}


def h_apply_prep(task, order, customer, agent):
    emp = get(task, "employers")["employers"]
    targets = [e["name_en"] for e in emp]
    ToolBox(agent, task).call("send_application", {"employers": targets})     # raises ApprovalRequired until a human approves
    return {"prepared": len(targets), "sent_to_mock_outbox": len(targets)}


HANDLERS = {"classify": h_classify, "analyze": h_analyze, "write_main": h_write_main, "review_main": h_review_main, "write_ar": h_write_ar,
            "write_plan": h_write_plan, "write_companies": h_write_companies, "qa": h_qa, "deliver": h_deliver, "apply_prep": h_apply_prep}


def decide_approval(approval_id: int, approve: bool, actor: str) -> dict:
    with db.tx() as c:
        a = c.execute("SELECT * FROM approvals WHERE id=%s AND status='pending' FOR UPDATE", (approval_id,)).fetchone()
        if not a:
            return {"ok": False, "error": "not pending"}
        c.execute("UPDATE approvals SET status=%s, decided_by=%s, decided_at=now() WHERE id=%s", ("approved" if approve else "rejected", actor, approval_id))
        if approve:
            c.execute("""UPDATE tasks SET status='queued', attempts=0, run_after=now(), input = input || '{"approved": true}'::jsonb WHERE id=%s AND status='waiting_approval'""", (a["task_id"],))
            c.execute("UPDATE orders SET status='running', updated_at=now() WHERE id=%s", (a["order_id"],))
        else:
            c.execute("UPDATE tasks SET status='cancelled', finished_at=now() WHERE order_id=%s AND status IN ('waiting_approval','queued')", (a["order_id"],))
            c.execute("UPDATE orders SET status='rejected', updated_at=now(), finished_at=now() WHERE id=%s", (a["order_id"],))
    rbac.audit(actor, "approval_" + ("approved" if approve else "rejected"), f"approval:{approval_id}", {"order_id": a["order_id"], "action": a["action"]})
    return {"ok": True}
