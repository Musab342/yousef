"""Test store: posts signed order webhooks to the lab API (the stand-in for the Salla store)."""
from __future__ import annotations
import argparse, hashlib, hmac, json, random, time
from concurrent.futures import ThreadPoolExecutor
import httpx
from .. import config
from . import synth

URL = f"http://127.0.0.1:{config.API_PORT}/hook/store"


def send(event: dict, client: httpx.Client | None = None) -> httpx.Response:
    body = json.dumps(event, ensure_ascii=False).encode()
    sig = hmac.new((config.secret("store_webhook_secret") or "").encode(), body, hashlib.sha256).hexdigest()
    return (client or httpx).post(URL, content=body, headers={"content-type": "application/json", "x-lab-signature": sig}, timeout=10)


def burst(start: int, n: int, seed: int = 1, product: str | None = None, threads: int = 32) -> list[int]:
    rng = random.Random(seed)
    events = [synth.order_event(start + i, rng, product=product) for i in range(n)]
    with httpx.Client(trust_env=False) as c, ThreadPoolExecutor(threads) as ex:
        return [r.status_code for r in ex.map(lambda e: send(e, c), events)]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--start", type=int, default=int(time.time()) % 10_000_000); ap.add_argument("-n", type=int, default=1); ap.add_argument("--product")
    a = ap.parse_args()
    codes = burst(a.start, a.n, product=a.product)
    print({c: codes.count(c) for c in set(codes)})
