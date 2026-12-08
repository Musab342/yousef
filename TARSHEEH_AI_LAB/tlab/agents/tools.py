"""Scoped tools. An agent can call only the tools its definition lists, and every tool is bound
to the task's own customer. There is no generic SQL, filesystem or HTTP tool."""
from __future__ import annotations
from .. import db
from ..security import rbac


class PermissionDenied(RuntimeError):
    pass


class ApprovalRequired(RuntimeError):
    def __init__(self, action: str, reason: str, payload: dict | None = None):
        super().__init__(f"approval required: {action}")
        self.action, self.reason, self.payload = action, reason, payload or {}


class ToolBox:
    def __init__(self, agent: dict, task: dict):
        self.agent, self.task = agent, task

    def call(self, name: str, args: dict) -> dict:
        if name not in self.agent.get("tools", []) or not hasattr(self, "_t_" + name):
            rbac.audit(self.agent["id"], "tool_denied", name, {"task_id": self.task["id"]})
            db.q("INSERT INTO alerts (level, kind, message, ref) VALUES ('warn','permission',%s,%s)", (f"agent {self.agent['id']} tried tool {name}", f"task:{self.task['id']}"))
            raise PermissionDenied(f"agent {self.agent['id']} may not call {name}")
        rbac.audit(self.agent["id"], "tool_call", name, {"task_id": self.task["id"]})
        return getattr(self, "_t_" + name)(**(args or {}))

    # ---- read tools ----
    def _t_employer_search(self, sector: str = "", city: str = "", limit: int = 20, exclude: list | None = None, **_) -> dict:
        limit = max(1, min(int(limit or 20), 500))
        rows = db.q("""SELECT name_en, name_ar, sector, city, careers_url FROM employers
                       WHERE NOT (name_en = ANY(%s)) ORDER BY (sector=%s) DESC, (city=%s) DESC, id LIMIT %s""",
                    (list(exclude or []), sector or "", city or "", limit))
        return {"rows": rows}

    def _t_memory_get(self, key: str, **_) -> dict:
        self._mem_ok(key)
        r = db.one("SELECT value FROM memory WHERE agent_id=%s AND customer_id=%s AND key=%s", (self.agent["id"], self.task["customer_id"], key))
        return {"value": r["value"] if r else None}

    def _t_memory_put(self, key: str, value=None, **_) -> dict:
        self._mem_ok(key)
        db.q("""INSERT INTO memory (agent_id, customer_id, key, value) VALUES (%s,%s,%s,%s)
                ON CONFLICT (agent_id, customer_id, key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""",
             (self.agent["id"], self.task["customer_id"], key, db.J(value)))
        return {"ok": True}

    def _mem_ok(self, key: str) -> None:
        m = self.agent.get("memory", {})
        if m.get("scope") != "customer" or key not in m.get("keys", []):
            raise PermissionDenied(f"memory key {key} not allowed for {self.agent['id']}")

    # ---- sensitive actions (all go to the mock outbox; nothing leaves the lab) ----
    def _sensitive(self, action: str, qa_clean: bool) -> None:
        mode = (self.agent.get("sensitive_actions") or {}).get(action, "always_approval")
        approved = bool((self.task.get("input") or {}).get("approved"))
        if approved or (mode == "auto_if_qa_clean" and qa_clean):
            return
        raise ApprovalRequired(action, "QA flags or policy require a human decision" if mode == "auto_if_qa_clean" else "this action always needs human approval")

    def _t_send_customer_message(self, template: str, body: str, qa_clean: bool = False, **_) -> dict:
        self._sensitive("send_customer_message", qa_clean)
        c = db.one("SELECT ref FROM customers WHERE id=%s", (self.task["customer_id"],))
        db.q("""INSERT INTO outbox (channel, to_ref, body, order_id, dedupe_key) VALUES ('whatsapp_mock', %s, %s, %s, %s) ON CONFLICT (dedupe_key) DO NOTHING""",
             (c["ref"], body, self.task["order_id"], f"{template}:{self.task['order_id']}"))
        return {"sent": True, "channel": "whatsapp_mock"}

    def _t_send_application(self, employers: list, **_) -> dict:
        self._sensitive("send_application", False)
        c = db.one("SELECT ref FROM customers WHERE id=%s", (self.task["customer_id"],))
        n = 0
        for e in employers[:500]:
            db.q("""INSERT INTO outbox (channel, to_ref, body, order_id, dedupe_key) VALUES ('email_mock', %s, %s, %s, %s) ON CONFLICT (dedupe_key) DO NOTHING""",
                 (e, f"application on behalf of {c['ref']}", self.task["order_id"], f"apply:{self.task['order_id']}:{e}"))
            n += 1
        return {"sent": n, "channel": "email_mock"}
