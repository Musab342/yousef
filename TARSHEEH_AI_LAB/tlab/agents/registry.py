"""Agent registry: YAML definitions are validated and stored in the agents table."""
from __future__ import annotations
import yaml
from .. import config, db

REQUIRED = ("id", "name", "description", "goal", "instructions", "task_type", "tools", "permissions", "memory", "limits", "error_handling", "evaluation")
_rules: list[str] = []


def load_file() -> tuple[list[dict], list[str]]:
    doc = yaml.safe_load((config.LAB / "agents" / "agents.yaml").read_text())
    for a in doc["agents"]:
        missing = [k for k in REQUIRED if k not in a]
        if missing:
            raise ValueError(f"agent {a.get('id')} missing fields: {missing}")
    return doc["agents"], doc.get("locked_rules", [])


def sync() -> int:
    agents, rules = load_file()
    for a in agents:
        db.q("INSERT INTO agents (id, spec) VALUES (%s,%s) ON CONFLICT (id) DO UPDATE SET spec=EXCLUDED.spec, updated_at=now()", (a["id"], db.J(a)))
    db.q("INSERT INTO settings (key, value) VALUES ('locked_rules', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (db.J(rules),))
    return len(agents)


def get(agent_id: str) -> dict:
    r = db.one("SELECT spec, enabled FROM agents WHERE id=%s", (agent_id,))
    if not r:
        raise KeyError(agent_id)
    return {**r["spec"], "enabled": r["enabled"]}


def locked_rules() -> list[str]:
    global _rules
    if not _rules:
        r = db.one("SELECT value FROM settings WHERE key='locked_rules'")
        _rules = r["value"] if r else []
    return _rules
