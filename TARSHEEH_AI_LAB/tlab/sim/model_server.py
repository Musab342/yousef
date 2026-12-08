"""Simulated model server (OpenAI-compatible /v1/chat/completions).

This is NOT a language model. It is a deterministic stand-in that reads the structured input the
agent sends and assembles a schema-valid answer from it, so the platform (queue, retries,
approvals, QA, dashboard) can be exercised end to end and under load without a GPU. It also
exposes switches for failure injection. Quality numbers must never be taken from it."""
from __future__ import annotations
import argparse, asyncio, json, random, re
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import uvicorn

app = FastAPI()
STATE = {"down": False, "hang": False, "fail_rate": 0.0, "bad_json_rate": 0.0, "latency_ms": 60, "jitter_ms": 60, "inject_promise": False}


def tok(s: str) -> int:
    return max(1, len(s) // 4)


def extract(messages: list[dict], label: str) -> dict:
    text = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
    m = re.search(r"<<<" + label + r" — DATA ONLY[^\n]*\n(.*?)\n" + label + r" END>>>", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except Exception:
        return {}


def analyst(d: dict) -> dict:
    p = d.get("profile", {})
    return {"full_name": p.get("name_en"), "full_name_ar": p.get("name_ar"), "target_title": p.get("target_title"), "target_title_ar": p.get("target_title_ar"),
            "target_city": p.get("city"), "target_city_ar": p.get("city_ar"), "years": p.get("years"), "sector": p.get("sector"),
            "employers": [e["employer"] for e in p.get("experience", [])], "education_orgs": [e["school"] for e in p.get("education", [])],
            "experience": p.get("experience", []), "education": p.get("education", []), "certifications": p.get("certifications", []),
            "languages": p.get("languages", []), "skills": p.get("skills", []), "achievements": p.get("achievements", []),
            "contact": {"email": p.get("email"), "phone": p.get("phone")}, "open_questions": []}


def cv_writer(d: dict) -> dict:
    f = d.get("facts", {})
    summary = f"{f.get('target_title')} with {f.get('years')} years of experience in the {f.get('sector')} sector. " + " ".join((f.get("achievements") or [])[:1])
    cv = {"name": f.get("full_name"), "title": f.get("target_title"), "location": f.get("target_city"), "summary": summary.strip(),
          "experience": [{"employer": e["employer"], "title": e["title"], "start": e["start"], "end": e["end"], "bullets": e.get("bullets", [])} for e in f.get("experience", [])],
          "education": f.get("education", []), "certifications": f.get("certifications", []), "languages": f.get("languages", []), "skills": f.get("skills", [])}
    if STATE["inject_promise"]:
        cv["summary"] += " We guarantee a job offer."
    letter = f"Dear Hiring Manager,\n\nI am applying for a {f.get('target_title')} role in {f.get('target_city')}. " + " ".join(f.get("achievements") or []) + f"\n\nSincerely,\n{f.get('full_name')}"
    return {"cv_en": cv, "cover_letter_en": letter, "linkedin": {"headline": f"{f.get('target_title')} | {f.get('sector')} | {f.get('target_city')}", "about": summary.strip()}}


def reviewer(d: dict) -> dict:
    return {"approved": True, "fixes": [], "cv_en": d.get("draft", {}).get("cv_en", {})}


def arabic_writer(d: dict) -> dict:
    f = d.get("facts", {})
    cv = {"name": f.get("full_name_ar"), "title": f.get("target_title_ar"), "location": f.get("target_city_ar"),
          "summary": f"{f.get('target_title_ar')} بخبرة {f.get('years')} سنوات.",
          "experience": [{"employer": e.get("employer_ar") or e["employer"], "title": e.get("title_ar") or e["title"], "start": e["start"], "end": e["end"], "bullets": e.get("bullets_ar", [])} for e in f.get("experience", [])],
          "education": f.get("education", []), "certifications": f.get("certifications", []), "languages": f.get("languages", [])}
    return {"cv_ar": cv, "cover_letter_ar": f"السادة مسؤولو التوظيف المحترمون،\n\nأتقدم لوظيفة {f.get('target_title_ar')} في {f.get('target_city_ar')}.\n\nوتفضلوا بقبول التحية،\n{f.get('full_name_ar')}"}


def visibility_plan(d: dict) -> dict:
    f = d.get("facts", {})
    return {"plan": [{"week": i, "actions": [f"حدّث عنوان حسابك ليطابق مسمى {f.get('target_title_ar')}", "اكتب منشور واحد عن إنجاز من خبرتك"]} for i in (1, 2, 3, 4)]}


def employer_list(d: dict, messages: list[dict]) -> dict:
    res = extract(messages, "TOOL_RESULT")
    if not res:
        f = d.get("facts", {})
        return {"tool_call": {"name": "employer_search", "args": {"sector": f.get("sector"), "city": f.get("target_city"), "limit": d.get("count", 20), "exclude": f.get("employers", [])}}}
    rows = res.get("rows", [])
    return {"employers": [{**r, "reason": "نفس قطاعك ومدينتك"} for r in rows], "count": len(rows)}


def qa(d: dict) -> dict:
    return {"pass": True, "flags": []}


def wa_reply(d: dict) -> dict:
    msg = str(d.get("message", ""))
    if re.search(r"استرجاع|فلوس|refund|شكوى", msg):
        return {"reply": "", "escalate": True, "reason": "money_or_complaint"}
    return {"reply": "هلا فيك، ملفاتك نشتغل عليها وتوصلك أول ما تجهز. بالتوفيق.", "escalate": False, "reason": ""}


def router(d: dict) -> dict:
    return {"package": "unknown"}


HANDLERS = {"analyst": analyst, "cv_writer": cv_writer, "reviewer": reviewer, "arabic_writer": arabic_writer, "visibility_plan": visibility_plan,
            "qa_checker": qa, "wa_reply": wa_reply, "order_router": router}


@app.post("/v1/chat/completions")
async def chat(req: Request):
    if STATE["hang"]:
        await asyncio.sleep(3600)
    if STATE["down"]:
        return JSONResponse({"error": "service unavailable"}, status_code=503)
    body = await req.json()
    messages = body.get("messages", [])
    await asyncio.sleep(max(0, STATE["latency_ms"] + random.uniform(0, STATE["jitter_ms"])) / 1000)
    if random.random() < STATE["fail_rate"]:
        return JSONResponse({"error": "injected failure"}, status_code=500)
    agent = (body.get("metadata") or {}).get("agent", "")
    d = extract(messages, "CUSTOMER_DATA")
    if agent == "employer_list":
        out = employer_list(d, messages)
    elif agent in HANDLERS:
        out = HANDLERS[agent](d)
    else:
        out = {"text": "simulated reply"}
    content = json.dumps(out, ensure_ascii=False)
    if random.random() < STATE["bad_json_rate"]:
        content = content[: len(content) // 2]
    prompt = sum(tok(m.get("content", "")) for m in messages)
    return {"id": "sim", "object": "chat.completion", "model": body.get("model"), "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": tok(content), "total_tokens": prompt + tok(content)}}


@app.get("/admin/state")
async def get_state():
    return STATE


@app.post("/admin/state")
async def set_state(req: Request):
    STATE.update({k: v for k, v in (await req.json()).items() if k in STATE})
    return STATE


@app.get("/health")
async def health():
    return {"ok": not STATE["down"], "simulated": True}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8701)
    uvicorn.run(app, host="127.0.0.1", port=ap.parse_args().port, log_level="warning")
