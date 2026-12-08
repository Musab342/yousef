"""Runs one agent call: builds the prompt from the unified definition, calls the gateway,
runs the tool loop, parses and validates the JSON output."""
from __future__ import annotations
import json
from ..gateway import gateway
from ..security import guard
from . import registry
from .tools import ToolBox


class OutputInvalid(RuntimeError):
    pass


def parse_json(text: str) -> dict:
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise OutputInvalid("model returned no JSON object")
    try:
        v = json.loads(text[i:j + 1])
    except json.JSONDecodeError as e:
        raise OutputInvalid(f"model returned invalid JSON: {e.msg}")
    if not isinstance(v, dict):
        raise OutputInvalid("model output is not a JSON object")
    return v


def system_prompt(agent: dict) -> str:
    rules = "\n".join(f"- {r}" for r in registry.locked_rules())
    return (f"You are Tarsheeh's {agent['name']}. Goal: {agent['goal']}\n\nInstructions:\n{agent['instructions']}\n\n"
            f"Rules that always apply:\n{rules}\n\nReturn ONLY one JSON object. No markdown, no commentary.")


def call_model(agent: dict, payload: dict, task: dict) -> tuple[dict, dict]:
    """Returns (output, meta). Raises OutputInvalid / gateway errors; the worker turns those into retries."""
    lim = agent["limits"]
    messages = [{"role": "system", "content": system_prompt(agent)},
                {"role": "user", "content": guard.wrap_untrusted("CUSTOMER_DATA", payload)}]
    box = ToolBox(agent, task)
    meta = {"calls": 0, "in_tok": 0, "out_tok": 0, "models": []}
    for _ in range(max(1, int(lim["max_calls_per_task"]))):
        res = gateway.complete(agent["task_type"], messages, agent_id=agent["id"], task_id=task["id"], max_tokens=int(lim["max_tokens"]),
                               daily_token_budget=int(lim["daily_tokens"]) or None)
        meta["calls"] += 1; meta["in_tok"] += res["in_tok"]; meta["out_tok"] += res["out_tok"]; meta["models"].append(res["model"])
        meta["fallback"] = meta.get("fallback", False) or res["fallback"]
        out = parse_json(res["text"])
        tc = out.get("tool_call")
        if isinstance(tc, dict) and tc.get("name"):
            result = box.call(str(tc["name"]), tc.get("args") or {})
            messages += [{"role": "assistant", "content": res["text"]},
                         {"role": "user", "content": guard.wrap_untrusted("TOOL_RESULT", result) + "\nNow return the final JSON object."}]
            continue
        missing = [k for k in agent["evaluation"].get("required_keys", []) if k not in out]
        if missing:
            raise OutputInvalid(f"missing keys: {missing}")
        return out, meta
    raise OutputInvalid("agent used all its model calls without a final answer")
