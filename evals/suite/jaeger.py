"""Leitura dos traces pela API HTTP do Jaeger (a mesma que o roteiro do avaliador usa)."""

from __future__ import annotations

import time
import urllib.parse
from typing import Callable, Iterator, Optional

from . import config
from .http import EvaluatorError, request


def _get(path: str, params: dict) -> object:
    url = f"{config.JAEGER}{path}?{urllib.parse.urlencode(params)}" if params else f"{config.JAEGER}{path}"
    resp = request("GET", url, timeout=15)
    if resp.status == 404:
        return None
    if resp.status != 200 or not isinstance(resp.body, dict):
        raise EvaluatorError(f"Jaeger {path}: HTTP {resp.status}: {resp.text[:200]}")
    return resp.body


def raw_dump(service: str = config.SERVICE, limit: int = 500) -> str:
    """Exatamente a consulta do roteiro: /api/traces?service=...&limit=500, como texto cru."""
    url = f"{config.JAEGER}/api/traces?service={service}&limit={limit}"
    resp = request("GET", url, timeout=30)
    if resp.status != 200:
        raise EvaluatorError(f"Jaeger: HTTP {resp.status} em {url}")
    return resp.text


def search(lookback_s: int = 300, limit: int = 200) -> list:
    now_us = int(time.time() * 1_000_000)
    body = _get("/api/traces", {"service": config.SERVICE, "limit": limit,
                                "start": now_us - lookback_s * 1_000_000, "end": now_us + 60_000_000})
    return (body or {}).get("data") or []


def get_trace(trace_id: str) -> Optional[dict]:
    body = _get(f"/api/traces/{trace_id}", {})
    data = (body or {}).get("data") or []
    return data[0] if data else None


def tags(obj: dict) -> dict:
    return {t["key"]: t.get("value") for t in obj.get("tags") or []}


def root_span(trace: dict) -> dict:
    ids = {s["spanID"] for s in trace["spans"]}
    roots = [s for s in trace["spans"]
             if not any(r.get("refType") == "CHILD_OF" and r.get("spanID") in ids for r in s.get("references") or [])]
    return min(roots or trace["spans"], key=lambda s: s["startTime"])


def process_tags(trace: dict, span: dict) -> dict:
    return tags((trace.get("processes") or {}).get(span.get("processID"), {}))


def latest_root_start() -> int:
    """Instante (relógio do container) do trace mais recente já gravado. Evita comparar relógio do host."""
    return max((root_span(t)["startTime"] for t in search() if t.get("spans")), default=0)


def wait_new_trace(after_us: int, match: Callable[[dict, dict], bool], timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        candidates = []
        for trace in search():
            if not trace.get("spans"):
                continue
            root = root_span(trace)
            if root["startTime"] > after_us and match(trace, root):
                candidates.append((root["startTime"], trace))
        if candidates:
            return max(candidates, key=lambda c: c[0])[1]
        time.sleep(0.5)
    raise EvaluatorError(f"nenhum trace novo de {config.SERVICE} chegou ao Jaeger em {timeout:.0f}s "
                         "(Collector ou exportação fora do ar?)")


def wait_trace_id(trace_id: str, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        trace = get_trace(trace_id)
        if trace and trace.get("spans"):
            return trace
        time.sleep(0.5)
    raise EvaluatorError(f"o trace {trace_id} não chegou ao Jaeger em {timeout:.0f}s")


def strings(obj: object) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from strings(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from strings(value)
