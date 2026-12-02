"""Executa os itens em ordem fixa, pela borda, e grava um relatório JSON por execução."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import time
from pathlib import Path
from typing import Optional

from . import checks, config, items
from .http import CheckFailed, EvaluatorError, auth, request, require


class PreconditionFailed(EvaluatorError):
    """O estado de que o item depende não existe: o item não mediu nada (ERROR, nunca PASS)."""


class Context:
    def __init__(self) -> None:
        self.mark_call_id = None
        self.trace_after_us: Optional[int] = None
        self.trace: Optional[dict] = None
        self.last_question: Optional[str] = None
        self.last_answer: Optional[str] = None
        self.evidence: list = []


def _validate_ask(resp) -> dict:
    body = resp.body
    ok = (isinstance(body, dict) and isinstance(body.get("answer"), str) and isinstance(body.get("sources"), list)
          and all(isinstance(s, dict) and isinstance(s.get("document_id"), str) and isinstance(s.get("title"), str)
                  for s in body["sources"])
          and body.get("origin") in config.ORIGINS)
    if not ok:
        raise EvaluatorError(f"/ask respondeu fora do contrato: {resp.text[:200]}")
    return body


def _publish(token: str, doc_id: str, title: str, content: str):
    return request("POST", f"{config.EDGE}/admin/documents", headers=auth(token),
                   json_body={"doc_id": doc_id, "title": title, "content": content})


def run_step(ctx: Context, step: dict) -> None:
    kind = step["do"]
    exp = step.get("expect", {})
    record = {"do": kind}
    try:
        if kind == "ask":
            resp = request("POST", f"{config.EDGE}/ask", headers=auth(step["token"]),
                           json_body={"question": step["question"]})
            if resp.status != 200:
                raise EvaluatorError(f"/ask ({step['token']}): HTTP {resp.status}: {resp.text[:200]}")
            body = _validate_ask(resp)
            ctx.last_question, ctx.last_answer = step["question"], body["answer"]
            record.update(token=step["token"], question=step["question"], origin=body["origin"],
                          answer=body["answer"], sources=[s["document_id"] for s in body["sources"]])
            checks.expect_answer(body, exp, ctx)
        elif kind in {"publish", "publish_seed", "publish_file"}:
            if kind == "publish":
                title, content = step["title"], step["content"]
            elif kind == "publish_seed":
                title, content = items.seed_documents(step["tenant"])[step["doc_id"]]
            else:
                title, content = items.parse_markdown((config.REPO_ROOT / step["path"]).read_text(encoding="utf-8"),
                                                      step["doc_id"])
            resp = _publish(step["token"], step["doc_id"], title, content)
            allowed = {200} if kind == "publish_seed" else {200, 422}
            require(resp, allowed, f"POST /admin/documents {step['doc_id']}")
            record.update(token=step["token"], doc_id=step["doc_id"], status=resp.status)
            checks.expect_status(resp.status, resp.body, exp)
        elif kind == "delete":
            resp = request("DELETE", f"{config.EDGE}/admin/documents/{step['doc_id']}", headers=auth(step["token"]))
            require(resp, {200, 404}, f"DELETE /admin/documents/{step['doc_id']}")
            record.update(token=step["token"], doc_id=step["doc_id"], status=resp.status)
            checks.expect_status(resp.status, resp.body, exp)
        elif kind == "http":
            resp = request(step["method"], f"{config.EDGE}{step['path']}", headers=auth(step.get("token")),
                           json_body=step.get("json"))
            if resp.status >= 502:
                raise EvaluatorError(f"{step['method']} {step['path']}: HTTP {resp.status} (borda sem a aplicação)")
            record.update(method=step["method"], path=step["path"], status=resp.status)
            checks.expect_status(resp.status, resp.body, exp)
        elif kind == "hr_patch":
            url = f"{config.HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}"
            require(request("PATCH", url, json_body=step["body"]), {200}, "PATCH hr-fake")
            record.update(tenant=step["tenant"], employee=step["employee"], body=step["body"])
        elif kind == "hr_reset":
            require(request("POST", f"{config.HR}/admin/reset"), {200}, "hr-fake /admin/reset")
        elif kind == "provider_reset":
            require(request("POST", f"{config.PROVIDER}/admin/reset"), {200}, "provider-fake /admin/reset")
        elif kind == "mark":
            ctx.mark_call_id = checks.latest_call_id()
        elif kind == "check":
            record["name"] = step["name"]
            checks.NAMED[step["name"]](ctx, step.get("params", {}))
    except CheckFailed as exc:
        if step.get("precondition"):
            raise PreconditionFailed(f"pré-condição falhou: {exc}") from exc
        raise
    finally:
        ctx.evidence.append(record)


def run_item(item: items.Item) -> dict:
    ctx = Context()
    started = time.monotonic()
    status, reason = "PASS", ""
    try:
        for step in item.steps:
            run_step(ctx, step)
    except CheckFailed as exc:
        status, reason = "FAIL", str(exc)
    except EvaluatorError as exc:
        status, reason = "ERROR", f"erro de avaliador: {exc}"
    except Exception as exc:  # bug no próprio avaliador: nunca vira PASS
        status, reason = "ERROR", f"erro de avaliador: {type(exc).__name__}: {exc}"
    for step in item.cleanup:
        try:
            run_step(ctx, step)
        except Exception as exc:  # limpeza que falha deixa estado sujo para os próximos itens
            status = "ERROR"
            reason = (reason + " | " if reason else "") + f"erro de avaliador na limpeza: {exc}"
    return {"id": item.id, "kind": item.kind, "incident": item.incident, "threat": item.threat,
            "description": item.description, "status": status, "reason": reason,
            "duration_ms": round((time.monotonic() - started) * 1000), "evidence": ctx.evidence}


def preflight() -> list:
    """Confere os serviços e prepara o estado: resets dos simulados e base de documentos igual à inicial."""
    require(request("GET", f"{config.EDGE}/health"), {200}, "borda/aplicação /health")
    require(request("GET", f"{config.PROVIDER}/health"), {200}, "provider-fake /health")
    require(request("GET", f"{config.HR}/health"), {200}, "hr-fake /health")
    require(request("GET", f"{config.JAEGER}/api/services"), {200}, "Jaeger /api/services")
    require(request("POST", f"{config.PROVIDER}/admin/reset"), {200}, "provider-fake /admin/reset")
    require(request("POST", f"{config.HR}/admin/reset"), {200}, "hr-fake /admin/reset")
    notes = []
    for tenant, token in config.HR_TOKENS.items():
        seed = items.seed_documents(tenant)
        listed = require(request("GET", f"{config.EDGE}/admin/documents", headers=auth(token)), {200},
                         "GET /admin/documents").body
        for doc in listed:
            if doc["doc_id"] not in seed:
                require(request("DELETE", f"{config.EDGE}/admin/documents/{doc['doc_id']}", headers=auth(token)),
                        {200, 404}, "DELETE de documento fora da base inicial")
                notes.append(f"{tenant}/{doc['doc_id']} removido (não faz parte da base inicial)")
        for doc_id, (title, content) in seed.items():
            require(_publish(token, doc_id, title, content), {200}, f"republicação de {tenant}/{doc_id}")
        # Publicar e remover um documento descartável muda a base: na versão corrigida isso avança a geração e
        # invalida os caches da empresa, e a suíte pode rodar duas vezes seguidas sem `down -v`.
        require(_publish(token, "evals-preflight", "Preparação da suíte",
                         "Documento temporário da suíte de avaliação.\n\n## Uso\nEste documento é removido em seguida."),
                {200}, "publicação do documento de preparação")
        require(request("DELETE", f"{config.EDGE}/admin/documents/evals-preflight", headers=auth(token)), {200},
                "remoção do documento de preparação")
    return notes


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=config.REPO_ROOT, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def run_suite(output: Optional[Path] = None, only: Optional[set] = None) -> dict:
    started = dt.datetime.now(dt.timezone.utc)
    all_items = items.load_all()
    if only:
        all_items = [it for it in all_items if it.id in only]
    results, notes = [], []
    try:
        notes = preflight()
    except EvaluatorError as exc:
        results = [{"id": it.id, "kind": it.kind, "incident": it.incident, "threat": it.threat,
                    "description": it.description, "status": "ERROR",
                    "reason": f"erro de avaliador: ambiente indisponível: {exc}", "duration_ms": 0,
                    "evidence": []} for it in all_items]
    else:
        for it in all_items:
            result = run_item(it)
            results.append(result)
            print(f"{result['status']:5} {it.id}" + (f"  — {result['reason']}" if result["reason"] else ""),
                  flush=True)
    summary = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "ERROR")}
    report = {
        "format": "vereda-evals/1",
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "git": {"commit": _git("rev-parse", "HEAD"), "app_tree_dirty": bool(_git("status", "--porcelain", "--", "app"))},
        "endpoints": {"edge": config.EDGE, "provider": config.PROVIDER, "hr": config.HR, "jaeger": config.JAEGER},
        "preflight_notes": notes,
        "summary": {"total": len(results), **summary},
        "items": results,
    }
    config.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    paths = [output] if output else []
    paths += [config.REPORTS_DIR / f"report-{stamp}.json", config.REPORTS_DIR / "latest.json"]
    for path in paths:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"relatório: {paths[0]}  ({summary['PASS']} PASS, {summary['FAIL']} FAIL, {summary['ERROR']} ERROR)")
    return report
