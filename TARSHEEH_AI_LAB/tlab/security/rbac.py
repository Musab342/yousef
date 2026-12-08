"""Role-based access. Tokens are stored only as SHA-256 hashes; plaintext lives in var/secrets."""
from __future__ import annotations
import hashlib, hmac, secrets
from .. import db, config

ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}
# action -> minimum role
PERMISSIONS = {
    "read": "viewer",
    "approve": "operator", "retry_task": "operator", "toggle_agent": "operator", "compare_models": "operator",
    "change_policy": "admin", "reload_config": "admin", "inject_failure": "admin",
}


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ensure_users() -> None:
    """Create one lab user per role on first init. Tokens are written to var/secrets (0600), never printed."""
    for name, role in (("lab-admin", "admin"), ("lab-operator", "operator"), ("lab-viewer", "viewer")):
        if db.one("SELECT 1 FROM users WHERE name=%s", (name,)):
            continue
        tok = "tlab_" + secrets.token_urlsafe(24)
        p = config.SECRETS / f"token_{role}"
        p.write_text(tok); p.chmod(0o600)
        db.q("INSERT INTO users (name, role, token_sha256) VALUES (%s,%s,%s)", (name, role, sha(tok)))


def authenticate(token: str | None) -> dict | None:
    if not token:
        return None
    return db.one("SELECT name, role FROM users WHERE token_sha256=%s", (sha(token),))


def allowed(role: str, action: str) -> bool:
    return ROLE_RANK.get(role, 0) >= ROLE_RANK[PERMISSIONS[action]]


def verify_signature(secret: str, body: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    mac = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, signature)


def audit(actor: str, action: str, target: str | None = None, detail: dict | None = None) -> None:
    db.q("INSERT INTO audit_log (actor, action, target, detail) VALUES (%s,%s,%s,%s)", (actor, action, target, db.J(detail or {})))
