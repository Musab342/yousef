"""Outbound HTTP guard. Every HTTP call the lab makes goes through client(); a host is allowed
only if it is loopback or explicitly allowlisted, and production hosts are refused always."""
from __future__ import annotations
from urllib.parse import urlparse
import httpx
from .. import config

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class EgressDenied(RuntimeError):
    pass


def check(url: str, extra_allowed: set[str] | None = None) -> None:
    host = (urlparse(url).hostname or "").lower()
    if any(host == p or host.endswith("." + p) for p in config.PRODUCTION_HOST_PATTERNS):
        raise EgressDenied(f"production host refused: {host}")
    if host in LOOPBACK or host in (extra_allowed or set()):
        return
    raise EgressDenied(f"host not allowlisted: {host}")


def client(timeout: float, extra_allowed: set[str] | None = None) -> httpx.Client:
    def hook(request: httpx.Request) -> None:
        check(str(request.url), extra_allowed)
    return httpx.Client(timeout=timeout, event_hooks={"request": [hook]}, trust_env=False)
