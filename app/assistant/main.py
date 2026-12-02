import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from opentelemetry.trace import SpanKind

from . import cache, config, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


def _finish(root, response: dict, origin: str) -> dict:
    root.set_attribute("app.origin", origin)
    telemetry.capture(root, "app.answer", response["answer"])
    return {**response, "origin": origin}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question
    tracer = telemetry.tracer

    with tracer.start_as_current_span("ask", kind=SpanKind.SERVER) as root:
        root.set_attribute("app.tenant_id", tenant_id)
        root.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(root, "app.question", question)
        # ADR 0001: resposta que depende do colaborador não é lida nem gravada no cache.
        personal = hr.is_personal(question)
        root.set_attribute("app.personal", personal)
        generation = cache.current_generation(tenant_id)
        root.set_attribute("app.kb_generation", generation)

        with tracer.start_as_current_span("cache.lookup") as span:
            span.set_attribute("app.cache.layer", "exact")
            if personal:
                span.set_attribute("app.cache.decision", "bypass_personal")
                cached = None
            else:
                cached = cache.get_exact(tenant_id, generation, question)
                span.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            return _finish(root, cached, "exact_cache")

        embedding = llm.embed([question])[0]
        if not personal:
            with tracer.start_as_current_span("cache.lookup") as span:
                span.set_attribute("app.cache.layer", "semantic")
                semantic = cache.get_semantic(tenant_id, generation, embedding)
                span.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    span.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                return _finish(root, semantic[0], "semantic_cache")

        employee = None
        if personal and x_employee_id:
            with tracer.start_as_current_span("hr.get_employee") as span:
                employee = hr.get_employee(tenant_id, x_employee_id)
                span.set_attribute("app.hr.found", employee is not None)
        with tracer.start_as_current_span("retrieval.search") as span:
            chunks = retrieval.search(tenant_id, embedding)
            span.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
            span.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
        messages = build_messages(tenant_id, question, chunks, employee)
        text, _usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        with tracer.start_as_current_span("output.guard") as span:
            answer, sources, violations = content_policy.guard_answer(answer, sources, tenant_id)
            span.set_attribute("app.guard.blocked", bool(violations))
            if violations:
                span.set_attribute("app.guard.rules", sorted({v.rule for v in violations}))
        response = {"answer": answer, "sources": sources}

        # ADR 0001 e 0004: só vai ao cache a resposta reaproveitável. A pessoal depende do colaborador; a que a guarda
        # trocou pelo aviso padrão volta ao modelo e à guarda na próxima vez, em vez de ficar servida pelo cache.
        skip_reason = "personal" if personal else "guard_blocked" if violations else None
        with tracer.start_as_current_span("cache.store") as span:
            span.set_attribute("app.cache.stored", skip_reason is None)
            if skip_reason:
                span.set_attribute("app.cache.skip_reason", skip_reason)
            else:
                cache.put_exact(tenant_id, generation, question, response)
                cache.put_semantic(tenant_id, generation, question, embedding, response)
        return _finish(root, response, "model")


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with telemetry.tracer.start_as_current_span("documents.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        # ADR 0004: quem escreve na base escreve no prompt de todo mundo. A política roda antes de gravar.
        violations = content_policy.check_document(body.title, body.content, tenant_id)
        span.set_attribute("app.policy.rejected", bool(violations))
        if not violations:
            knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
            return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}
        span.set_attribute("app.policy.rules", sorted({v.rule for v in violations}))
    # A recusa sai depois do span (ADR 0004 e 0005): o trecho recusado pode ter CPF e vai só na resposta 422 a quem
    # publicou. Levantada dentro do span, a exceção iria para o status.message e para um evento do trace.
    raise HTTPException(status_code=422, detail={
        "motivo": "documento recusado pela política de conteúdo da base de conhecimento",
        "violacoes": [v.as_dict() for v in violations]})


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
