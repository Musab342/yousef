"""Lab admin CLI: init (database, schema, agents, users, seed data)."""
from __future__ import annotations
import secrets, sys
import psycopg
from . import config, db
from .agents import registry
from .security import rbac
from .sim import synth


def init() -> None:
    app_pw = config.secret("pg_app")
    with psycopg.connect(config.pg_dsn("postgres", "postgres"), autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (config.PG_USER,)).fetchone():
            c.execute(psycopg.sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(psycopg.sql.Identifier(config.PG_USER), psycopg.sql.Literal(app_pw)))
        if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (config.PG_DB,)).fetchone():
            c.execute(psycopg.sql.SQL("CREATE DATABASE {} OWNER {}").format(psycopg.sql.Identifier(config.PG_DB), psycopg.sql.Identifier(config.PG_USER)))
    with psycopg.connect(config.pg_dsn(), autocommit=True) as c:
        c.execute(db.SCHEMA)
    n = registry.sync()
    rbac.ensure_users()
    p = config.SECRETS / "store_webhook_secret"
    if not p.exists():
        p.write_text(secrets.token_hex(32)); p.chmod(0o600)
    if not db.one("SELECT 1 FROM employers LIMIT 1"):
        with db.pool().connection() as c, c.cursor() as cur:
            cur.executemany("INSERT INTO employers (name_en, name_ar, sector, city, careers_url) VALUES (%s,%s,%s,%s,%s)", synth.employers())
    print(f"init ok: {n} agents, {db.one('SELECT count(*) AS n FROM employers')['n']} synthetic employers")


def reset() -> None:
    """Empty run data (orders, tasks, logs). Keeps agents, users, employers."""
    db.q("TRUNCATE approvals, artifacts, tasks, orders, customers, webhook_events, llm_calls, outbox, alerts, memory, audit_log RESTART IDENTITY CASCADE")
    db.q("DELETE FROM settings WHERE key IN ('chaos','fallback_policy','provider_enabled')")
    db.q("UPDATE agents SET enabled=true")
    print("reset ok")


if __name__ == "__main__":
    {"init": init, "reset": reset}[sys.argv[1]]()
    db.close()
