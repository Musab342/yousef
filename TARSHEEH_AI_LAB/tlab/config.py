"""Lab configuration. Every value is lab-only; nothing here points at production."""
from __future__ import annotations
import os
from pathlib import Path
import yaml

ENV_NAME = "TARSHEEH_AI_LAB"
LAB = Path(__file__).resolve().parent.parent
VAR = LAB / "var"
SECRETS = VAR / "secrets"
FILES = VAR / "files"

PG_PORT = int(os.environ.get("LAB_PG_PORT", "55432"))
API_PORT = int(os.environ.get("LAB_API_PORT", "8700"))
MODEL_PORT = int(os.environ.get("LAB_MODEL_PORT", "8701"))
PG_DB = "tlab"
PG_USER = "tlab"

# Hosts that belong to production or to real outbound channels. The lab HTTP client
# refuses them unconditionally: no config switch can enable them.
PRODUCTION_HOST_PATTERNS = (
    "tarsheehsa.com", "workers.dev", "platform.bird.com", "bird.com", "salla.dev", "salla.sa",
    "salla.network", "tabby.ai", "tamara.co", "tiktok.com", "api.cloudflare.com",
)


def secret(name: str) -> str | None:
    """Read a lab secret from env (TLAB_<NAME>) or var/secrets/<name>. Never logged."""
    v = os.environ.get("TLAB_" + name.upper())
    if v:
        return v
    p = SECRETS / name
    return p.read_text().strip() if p.exists() else None


def pg_dsn(user: str = PG_USER, db: str = PG_DB) -> str:
    pw = secret("pg_app" if user == PG_USER else "pg_superuser")
    return f"host=127.0.0.1 port={PG_PORT} dbname={db} user={user} password={pw} connect_timeout=3"


_cache: dict = {}


def load(name: str) -> dict:
    """Load config/<name>.yaml (cached; call reload() after edits)."""
    if name not in _cache:
        _cache[name] = yaml.safe_load((LAB / "config" / f"{name}.yaml").read_text()) or {}
    return _cache[name]


def reload() -> None:
    _cache.clear()
