"""Cache de respostas: exato e semântico, sempre no escopo (empresa, geração da base). ADR 0001 e 0002.

A chave contém tudo de que uma resposta reaproveitável depende: a empresa (documentos e nome), a geração da
base (versão do índice) e a pergunta. Respostas pessoais dependem também do colaborador e do hr-fake, que muda
sem avisar: elas não entram no cache (a decisão fica em main.py, antes de qualquer leitura).
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(tenant_id: str, generation: int, question: str) -> str:
    return hashlib.sha256(f"{tenant_id}\x1f{generation}\x1f{normalize(question)}".encode()).hexdigest()


def current_generation(tenant_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT generation FROM kb_state WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return int(row[0]) if row else 0


def get_exact(tenant_id: str, generation: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response FROM answer_cache WHERE cache_key = %s AND tenant_id = %s AND generation = %s",
            (exact_key(tenant_id, generation, question), tenant_id, generation)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, generation: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, generation, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(tenant_id, generation, question), tenant_id, generation, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, generation: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND generation = %s "
            "ORDER BY embedding <=> %s::vector, created_at DESC LIMIT 1",
            (vector, tenant_id, generation, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, generation: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, generation, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (tenant_id, generation, question, db.vector_literal(embedding), Jsonb(response)))
