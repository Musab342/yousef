"""PostgreSQL access. One pool per process; all SQL lives in the layer that owns the table."""
from __future__ import annotations
import contextlib, json, threading
from typing import Any, Iterator
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from . import config

_pool: ConnectionPool | None = None
_lock = threading.Lock()


def pool() -> ConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(config.pg_dsn(), min_size=1, max_size=40, timeout=5,
                                   kwargs={"row_factory": dict_row, "autocommit": True},
                                   reconnect_timeout=2, open=False)
            _pool.open(wait=False)
    return _pool


def close() -> None:
    global _pool
    if _pool is not None:
        _pool.close(); _pool = None


def q(sql: str, params: tuple | dict | None = None) -> list[dict]:
    with pool().connection() as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def one(sql: str, params: tuple | dict | None = None) -> dict | None:
    r = q(sql, params)
    return r[0] if r else None


@contextlib.contextmanager
def tx() -> Iterator[psycopg.Connection]:
    with pool().connection() as c:
        with c.transaction():
            yield c


def J(v: Any) -> Jsonb:
    return Jsonb(v, dumps=lambda o: json.dumps(o, ensure_ascii=False, default=str))


def healthy() -> bool:
    try:
        return one("SELECT 1 AS ok") is not None
    except Exception:
        return False


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id serial PRIMARY KEY, name text UNIQUE NOT NULL, role text NOT NULL CHECK (role IN ('admin','operator','viewer')), token_sha256 text UNIQUE NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS agents (id text PRIMARY KEY, spec jsonb NOT NULL, enabled boolean NOT NULL DEFAULT true, updated_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS settings (key text PRIMARY KEY, value jsonb NOT NULL, updated_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS webhook_events (source text NOT NULL, event_id text NOT NULL, payload jsonb, received_at timestamptz DEFAULT now(), PRIMARY KEY (source, event_id));
CREATE TABLE IF NOT EXISTS customers (id serial PRIMARY KEY, ref text UNIQUE NOT NULL, name text NOT NULL, profile jsonb NOT NULL DEFAULT '{}', created_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS orders (id serial PRIMARY KEY, store_order_no text UNIQUE NOT NULL, customer_id int NOT NULL REFERENCES customers(id), product text, package text, status text NOT NULL DEFAULT 'received', flags jsonb NOT NULL DEFAULT '[]', created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now(), finished_at timestamptz);
CREATE TABLE IF NOT EXISTS tasks (id bigserial PRIMARY KEY, order_id int NOT NULL REFERENCES orders(id), customer_id int NOT NULL, seq int NOT NULL, step text NOT NULL, agent_id text NOT NULL, status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','waiting_approval','dead','cancelled')), attempts int NOT NULL DEFAULT 0, max_attempts int NOT NULL DEFAULT 3, run_after timestamptz NOT NULL DEFAULT now(), lease_until timestamptz, worker_id text, input jsonb NOT NULL DEFAULT '{}', output jsonb, error text, created_at timestamptz DEFAULT now(), started_at timestamptz, finished_at timestamptz, UNIQUE (order_id, step));
CREATE INDEX IF NOT EXISTS tasks_claim ON tasks (status, run_after);
CREATE INDEX IF NOT EXISTS tasks_order ON tasks (order_id, seq);
CREATE TABLE IF NOT EXISTS artifacts (id bigserial PRIMARY KEY, order_id int NOT NULL, customer_id int NOT NULL, kind text NOT NULL, content jsonb NOT NULL, created_at timestamptz DEFAULT now(), UNIQUE (order_id, kind));
CREATE TABLE IF NOT EXISTS approvals (id bigserial PRIMARY KEY, task_id bigint NOT NULL REFERENCES tasks(id), order_id int NOT NULL, action text NOT NULL, reason text, payload jsonb, status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')), decided_by text, decided_at timestamptz, created_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS llm_calls (id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), agent_id text, task_id bigint, task_type text, provider text, model text, status text, attempt int, latency_ms int, in_tok int, out_tok int, cost_usd numeric(12,6) DEFAULT 0, fallback boolean DEFAULT false, external boolean DEFAULT false, simulated boolean DEFAULT false, error text);
CREATE INDEX IF NOT EXISTS llm_calls_ts ON llm_calls (ts);
CREATE TABLE IF NOT EXISTS audit_log (id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), actor text NOT NULL, action text NOT NULL, target text, detail jsonb);
CREATE TABLE IF NOT EXISTS outbox (id bigserial PRIMARY KEY, channel text NOT NULL, to_ref text NOT NULL, body text NOT NULL, order_id int, dedupe_key text UNIQUE, status text NOT NULL DEFAULT 'mock_delivered', created_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS alerts (id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), level text NOT NULL, kind text NOT NULL, message text NOT NULL, ref text, resolved boolean DEFAULT false);
CREATE TABLE IF NOT EXISTS memory (agent_id text NOT NULL, customer_id int NOT NULL, key text NOT NULL, value jsonb NOT NULL, updated_at timestamptz DEFAULT now(), PRIMARY KEY (agent_id, customer_id, key));
CREATE TABLE IF NOT EXISTS employers (id serial PRIMARY KEY, name_en text NOT NULL, name_ar text NOT NULL, sector text NOT NULL, city text NOT NULL, careers_url text);
CREATE TABLE IF NOT EXISTS bench_results (id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), suite text NOT NULL, name text NOT NULL, data jsonb NOT NULL);
"""
