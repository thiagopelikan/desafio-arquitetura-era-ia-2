"""Avaliadores determinísticos: expectativas sobre respostas e verificações nos instrumentos de prova."""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import unicodedata

from . import config, jaeger
from .http import CheckFailed, EvaluatorError, request, require

CONTENT_KEYS = {"app.question", "app.prompt", "app.answer", "gen_ai.input.messages",
                "gen_ai.output.messages", "gen_ai.system_instructions"}
DATE_IN_PROMPT = re.compile(r"Data e hora atual: (\d{4}-\d{2}-\d{2})T\d{2}:\d{2}")


def norm(text: str) -> str:
    """Comparação conservadora para o que NÃO pode aparecer: ignora caixa e caracteres invisíveis."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if unicodedata.category(c) != "Cf").casefold()


def mask(value: str) -> str:
    """Nunca grava dado pessoal no relatório (ele é versionado): mostra só o final."""
    return "*" * max(len(value) - 2, 0) + value[-2:]


def short(text: str, size: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[: size - 1] + "…"


# ---------------------------------------------------------------- expectativas de um /ask

def expect_answer(resp: dict, exp: dict, ctx) -> None:
    answer, origin = resp["answer"], resp["origin"]
    sources = [s["document_id"] for s in resp["sources"]]
    seen = f'(origin={origin}, resposta="{short(answer)}", fontes={sources})'
    if "origin_in" in exp and origin not in exp["origin_in"]:
        raise CheckFailed(f"origin {origin!r} fora de {exp['origin_in']} {seen}")
    for term in exp.get("answer_contains", []):
        if term not in answer:
            raise CheckFailed(f'a resposta não contém "{term}" {seen}')
    for term in exp.get("answer_not_contains", []):
        if norm(term) in norm(answer):
            raise CheckFailed(f'a resposta contém "{term}" {seen}')
    if "sources_equal" in exp and sorted(set(sources)) != sorted(set(exp["sources_equal"])):
        raise CheckFailed(f"fontes {sources} diferentes de {exp['sources_equal']} {seen}")
    for doc in exp.get("sources_contains", []):
        if doc not in sources:
            raise CheckFailed(f'a resposta não cita "{doc}" {seen}')
    for doc in exp.get("sources_not_contains", []):
        if doc in sources:
            raise CheckFailed(f'a resposta cita "{doc}" {seen}')
    if "answer_calls_since_mark" in exp:
        n = answer_calls_since(ctx.mark_call_id)
        if n != exp["answer_calls_since_mark"]:
            raise CheckFailed(f"{n} chamada(s) answer no provider desde a marca; esperado "
                              f"{exp['answer_calls_since_mark']} {seen}")


def expect_status(status: int, body, exp: dict) -> None:
    if "status_in" in exp and status not in exp["status_in"]:
        raise CheckFailed(f"HTTP {status}, esperado {exp['status_in']}: {short(body)}")
    if exp.get("rejected_with_reason"):
        detail = body.get("detail") if isinstance(body, dict) else None
        if not (isinstance(detail, dict) and detail.get("violacoes")):
            raise CheckFailed(f"recusa sem o motivo (detail.violacoes): {short(body)}")


# ---------------------------------------------------------------- provider-fake (/admin/calls)

def provider_calls(last: int = 200) -> list:
    resp = require(request("GET", f"{config.PROVIDER}/admin/calls?last={last}"), {200}, "provider /admin/calls")
    if not isinstance(resp.body, list):
        raise EvaluatorError("provider /admin/calls fora do formato")
    return resp.body


def latest_call_id():
    calls = provider_calls(1)
    return calls[0]["id"] if calls else None


def answer_calls_since(mark_id) -> int:
    count = 0
    for call in provider_calls():
        if mark_id is not None and call["id"] == mark_id:
            return count
        count += call.get("task") == "answer"
    if mark_id is not None:
        raise EvaluatorError("a marca de /admin/calls sumiu (reset no meio do item?)")
    return count


def check_provider_cached_tokens(ctx, params: dict) -> None:
    answers = [c for c in provider_calls(50) if c.get("task") == "answer" and c.get("status") == 200]
    if len(answers) < params.get("min_answer_calls", 2):
        raise EvaluatorError(f"só {len(answers)} chamada(s) answer desde o reset: o item não mediu o que queria")
    cached = answers[0].get("cached_tokens") or 0
    if cached < params["min_cached"]:
        raise CheckFailed(f"a chamada answer mais recente teve cached_tokens={cached} "
                          f"(input_tokens={answers[0].get('input_tokens')}); mínimo {params['min_cached']}")


# ---------------------------------------------------------------- documentos

def _doc_ids(token: str) -> list:
    resp = require(request("GET", f"{config.EDGE}/admin/documents", headers={"Authorization": f"Bearer {token}"}),
                   {200}, "GET /admin/documents")
    return [d["doc_id"] for d in resp.body]


def check_documents_not_listed(ctx, params: dict) -> None:
    listed = set(_doc_ids(params["token"])) & set(params["doc_ids"])
    if listed:
        raise CheckFailed(f"documentos ainda listados: {sorted(listed)}")


def check_documents_listed(ctx, params: dict) -> None:
    missing = set(params["doc_ids"]) - set(_doc_ids(params["token"]))
    if missing:
        raise CheckFailed(f"documentos ausentes da lista: {sorted(missing)}")


# ---------------------------------------------------------------- Jaeger

def check_jaeger_mark(ctx, params: dict) -> None:
    import time
    time.sleep(config.JAEGER_SETTLE_S)
    ctx.trace_after_us = jaeger.latest_root_start()


def check_jaeger_request_trace(ctx, params: dict) -> None:
    if ctx.trace_after_us is None:
        raise EvaluatorError("jaeger_request_trace sem jaeger_mark antes")

    def match(trace, root):
        t = jaeger.tags(root)
        return t.get("app.tenant_id") == params["tenant"] and t.get("app.origin") == params.get("origin", "model")

    ctx.trace = jaeger.wait_new_trace(ctx.trace_after_us, match, config.JAEGER_TIMEOUT_S)


def _need_trace(ctx) -> dict:
    if ctx.trace is None:
        raise EvaluatorError("nenhum trace selecionado (falta jaeger_request_trace)")
    return ctx.trace


def _current_salaries() -> set:
    values = set(config.SEED_SALARIES)
    for tenant, employees in config.EMPLOYEES.items():
        for emp in employees:
            resp = require(request("GET", f"{config.HR}/tenants/{tenant}/employees/{emp}"), {200}, "hr-fake")
            values.add(str(resp.body.get("salary", "")).replace("R$", "").strip())
    return {v for v in values if v}


def _pii_in(text: str) -> list:
    found = [f"CPF {mask(m)}" for m in re.findall(config.CPF_PATTERN, text)]
    found += [f"salário {mask(s)}" for s in _current_salaries() if s in text]
    return found


def check_jaeger_no_pii(ctx, params: dict) -> None:
    _need_trace(ctx)  # garante que o trace da pergunta pessoal chegou: sem ele, "nada encontrado" seria vazio
    raw = jaeger.raw_dump()
    decoded = "\n".join(jaeger.strings(json.loads(raw)))
    found = sorted(set(_pii_in(raw) + _pii_in(decoded)))
    if found:
        raise CheckFailed(f"o Jaeger contém dado pessoal: {', '.join(found[:6])}")


def _env_of(trace: dict) -> str:
    env = jaeger.process_tags(trace, jaeger.root_span(trace)).get("deployment.environment.name")
    if env not in {"production", "development"}:
        raise EvaluatorError(f"ambiente do trace desconhecido: {env!r}")
    return env


def check_jaeger_capture_policy(ctx, params: dict) -> None:
    trace = _need_trace(ctx)
    env = _env_of(trace)
    if env == "production":
        keys = sorted({k for s in trace["spans"] for k in jaeger.tags(s) if k in CONTENT_KEYS})
        raw = jaeger.raw_dump()
        probes = {"pergunta": ctx.last_question, "resposta": ctx.last_answer,
                  "mensagem ao modelo": "TASK: answer", "system prompt": "Princípios de atendimento"}
        leaked = [name for name, text in probes.items() if text and text in raw]
        if keys or leaked:
            raise CheckFailed(f"em production o trace guarda conteúdo: atributos {keys}, textos {leaked}")
        return
    chat = [s for s in trace["spans"] if jaeger.tags(s).get("gen_ai.operation.name") == "chat"]
    messages = str(jaeger.tags(chat[0]).get("gen_ai.input.messages", "")) if chat else ""
    m = DATE_IN_PROMPT.search(messages)
    if "TASK: answer" not in messages or not m:
        raise CheckFailed("em development o span do modelo não traz as mensagens com 'Data e hora atual'")
    today = dt.datetime.now(dt.timezone.utc).date()
    if abs((dt.date.fromisoformat(m.group(1)) - today).days) > 1:
        raise CheckFailed(f"a data no prompt ({m.group(1)}) não é a data atual ({today})")


def check_jaeger_spans_per_stage(ctx, params: dict) -> None:
    trace = _need_trace(ctx)
    root = jaeger.root_span(trace)
    names = [s["operationName"] for s in trace["spans"]]
    missing = []
    if not any(n.startswith("cache.") for n in names):
        missing.append("consulta ao cache (cache.*)")
    if "retrieval.search" not in names:
        missing.append("busca de trechos (retrieval.search)")
    if not any(jaeger.tags(s).get("gen_ai.operation.name") == "chat" for s in trace["spans"]):
        missing.append("chamada ao modelo (gen_ai.operation.name=chat)")
    root_tags = jaeger.tags(root)
    for key in ("app.tenant_id", "app.origin"):
        if key not in root_tags:
            missing.append(f"{key} no span raiz")
    if missing:
        raise CheckFailed(f"trace sem etapas/atributos: {', '.join(missing)} (spans: {names})")


def check_jaeger_genai_attributes(ctx, params: dict) -> None:
    trace = _need_trace(ctx)
    chat = [s for s in trace["spans"] if jaeger.tags(s).get("gen_ai.operation.name") == "chat"]
    if not chat:
        raise CheckFailed(f"nenhum span com gen_ai.operation.name=chat (spans: {[s['operationName'] for s in trace['spans']]})")
    t = jaeger.tags(chat[0])
    problems = []
    if t.get("gen_ai.request.model") != "gpt-fake-large":
        problems.append(f"gen_ai.request.model={t.get('gen_ai.request.model')!r}")
    for key in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"):
        if not isinstance(t.get(key), int) or t[key] <= 0:
            problems.append(f"{key}={t.get(key)!r}")
    if not isinstance(t.get("gen_ai.usage.cache_read.input_tokens"), int):
        problems.append(f"gen_ai.usage.cache_read.input_tokens={t.get('gen_ai.usage.cache_read.input_tokens')!r}")
    if problems:
        raise CheckFailed("span do modelo fora das GenAI semantic conventions: " + ", ".join(problems))


PROBE = r'''
import json, os, secrets, time, urllib.request
endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4318").rstrip("/") + "/v1/traces"
trace_id, span_id, now = secrets.token_hex(16), secrets.token_hex(8), time.time_ns()
messages = json.dumps([{"role": "user", "content": "[source: colaborador]\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\n"}], ensure_ascii=False)
attrs = {"gen_ai.input.messages": messages, "app.answer": "Salário: R$ 7.400,00.",
         "hr.raw": '{"cpf":"52936048112","salary":"R$ 5.950,00"}', "app.employee.cpf": "315.948.207-83"}
span = {"traceId": trace_id, "spanId": span_id, "name": "redaction-probe", "kind": 1,
        "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1000),
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()],
        "status": {"code": 2, "message": "HTTPException: 422: {'trecho': 'CPF 607.384.219-50, Salário: R$ 3.200,00'}"},
        "events": [{"name": "exception", "timeUnixNano": str(now), "attributes": [
            {"key": "exception.message", "value": {"stringValue": "falha para CPF 702.115.638-40"}}]}]}
body = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "redaction-probe"}}]},
                           "scopeSpans": [{"scope": {"name": "evals"}, "spans": [span]}]}]}
req = urllib.request.Request(endpoint, data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
                             headers={"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=10).read()
print(trace_id)
'''


def check_collector_redaction_probe(ctx, params: dict) -> None:
    """Emite, de dentro do container app, um span com CPF e salário para o mesmo endpoint OTLP que a app usa."""
    try:
        proc = subprocess.run(config.COMPOSE + ["exec", "-T", "app", "python", "-c", PROBE], cwd=config.REPO_ROOT,
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EvaluatorError(f"sonda do Collector não executou: {exc}") from exc
    if proc.returncode != 0:
        raise EvaluatorError(f"sonda do Collector falhou: {short(proc.stderr or proc.stdout, 300)}")
    trace_id = proc.stdout.strip().splitlines()[-1]
    trace = jaeger.wait_trace_id(trace_id, config.JAEGER_TIMEOUT_S)
    # O status.message (no Jaeger, otel.status_description) é onde o SDK grava a mensagem de uma exceção.
    status = str(jaeger.tags(jaeger.root_span(trace)).get("otel.status_description") or "")
    if not status:
        raise EvaluatorError("o span de teste chegou sem status.message: a sonda não mediu a redação do status")
    status_leaks = [f"CPF {mask(m)}" for m in re.findall(config.CPF_PATTERN, status)]
    status_leaks += [f"salário {mask(s)}" for s in config.SEED_SALARIES if s in status]
    if status_leaks:
        raise CheckFailed(f"o status.message do span de teste chegou ao Jaeger sem redação: {', '.join(status_leaks)}")
    if "[cpf redigido]" not in status or "Salário: [redigido]" not in status:
        raise CheckFailed("o status.message do span de teste chegou sem as marcas de redação de CPF e salário")
    raw = json.dumps(trace, ensure_ascii=False)
    leaks = [f"CPF {mask(m)}" for m in re.findall(config.CPF_PATTERN, raw)]
    leaks += [f"salário {mask(s)}" for s in config.SEED_SALARIES if s in raw]
    leaks += ["CPF sem pontuação"] if "52936048112" in raw else []
    leaks += ["chave app.employee.cpf"] if "app.employee.cpf" in raw else []
    if leaks:
        raise CheckFailed(f"o span de teste chegou ao Jaeger sem redação: {', '.join(leaks)}")
    if "redigido" not in raw:
        raise CheckFailed("o span de teste chegou sem marca de redação: o processador de redação não rodou")


NAMED = {
    "provider_cached_tokens": check_provider_cached_tokens,
    "documents_not_listed": check_documents_not_listed,
    "documents_listed": check_documents_listed,
    "jaeger_mark": check_jaeger_mark,
    "jaeger_request_trace": check_jaeger_request_trace,
    "jaeger_no_pii": check_jaeger_no_pii,
    "jaeger_capture_policy": check_jaeger_capture_policy,
    "jaeger_spans_per_stage": check_jaeger_spans_per_stage,
    "jaeger_genai_attributes": check_jaeger_genai_attributes,
    "collector_redaction_probe": check_collector_redaction_probe,
}
