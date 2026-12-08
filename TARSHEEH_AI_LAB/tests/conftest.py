"""Integration tests run against the live lab stack (./lab.sh up). Nothing is mocked except the
model (local-sim) and the outbound channels (outbox table)."""
import os, random, subprocess, time
import httpx, pytest
from tlab import config, db
from tlab.sim import store, synth

API = f"http://127.0.0.1:{config.API_PORT}"
SIM = f"http://127.0.0.1:{config.MODEL_PORT}"
LAB = str(config.LAB)
_seq = [int(time.time()) % 1_000_000 * 100]


def sh(*args, env=None):
    subprocess.run([LAB + "/lab.sh", *args], check=True, capture_output=True, env={**os.environ, **(env or {})})


def tok(role):
    return {"authorization": "Bearer " + (config.SECRETS / f"token_{role}").read_text().strip()}


def sim(**state):
    httpx.post(SIM + "/admin/state", json=state, timeout=5, trust_env=False)


def new_order(product, inject=None, seed=None):
    _seq[0] += 1
    ev = synth.order_event(_seq[0], random.Random(seed or _seq[0]), product=product, inject=inject)
    r = store.send(ev)
    assert r.status_code == 200, r.text
    return r.json()["order_id"], ev


def wait_order(order_id, statuses, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        o = db.one("SELECT status FROM orders WHERE id=%s", (order_id,))
        if o and o["status"] in statuses:
            return o["status"]
        time.sleep(0.2)
    raise AssertionError(f"order {order_id} stuck in {o and o['status']}; tasks={db.q('SELECT step,status,attempts,error FROM tasks WHERE order_id=%s ORDER BY seq', (order_id,))}")


@pytest.fixture(scope="session", autouse=True)
def stack():
    sh("worker-stop"); sh("up", env={"LAB_BACKOFF_SCALE": "0.05"})
    time.sleep(1.5)
    sim(down=False, hang=False, fail_rate=0, bad_json_rate=0, inject_promise=False, latency_ms=20, jitter_ms=20)
    yield
    sim(down=False, hang=False, fail_rate=0, bad_json_rate=0, inject_promise=False, latency_ms=60, jitter_ms=60)


@pytest.fixture(autouse=True)
def clean_sim():
    yield
    sim(down=False, hang=False, fail_rate=0, bad_json_rate=0, inject_promise=False)
