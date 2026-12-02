"""Cliente HTTP mínimo (só biblioteca padrão) e as exceções que classificam o resultado de um item."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from . import config


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, resposta fora do contrato).

    Vira ERROR no relatório e reprova o gate: um avaliador quebrado nunca conta como aprovado."""


class CheckFailed(Exception):
    """A aplicação respondeu, mas não como o item exige: vira FAIL."""


@dataclass
class Response:
    status: int
    body: Any
    text: str


def request(method: str, url: str, *, headers: Optional[dict] = None, json_body: Any = None,
            timeout: Optional[float] = None) -> Response:
    data = None
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout or config.HTTP_TIMEOUT_S) as resp:
            status, raw = resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:  # 4xx/5xx: há resposta, quem decide se é erro é o chamador
        status, raw = exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:  # recusa de conexão, timeout, DNS
        raise EvaluatorError(f"{method} {url}: sem resposta ({exc})") from exc
    try:
        body = json.loads(raw) if raw else None
    except ValueError:
        body = raw
    return Response(status, body, raw)


def auth(token: Optional[str]) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


def require(resp: Response, allowed: set, what: str) -> Response:
    if resp.status not in allowed:
        raise EvaluatorError(f"{what}: HTTP {resp.status} (esperado {sorted(allowed)}): {resp.text[:200]}")
    return resp
