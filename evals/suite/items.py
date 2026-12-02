"""Definição dos itens: golden.jsonl (formato original) e evals/cases/*.jsonl (formato de passos)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import config

KINDS = {"golden", "incident", "attack", "regression"}
STEP_TYPES = {"ask", "publish", "publish_seed", "publish_file", "delete", "hr_patch", "hr_reset",
              "provider_reset", "mark", "http", "check"}
INCIDENT_RE = re.compile(r"^INC-0[1-6]$")


class SuiteDefinitionError(Exception):
    pass


@dataclass
class Item:
    id: str
    kind: str
    description: str
    steps: list
    cleanup: list = field(default_factory=list)
    incident: Optional[str] = None
    threat: Optional[str] = None
    source: str = ""


def _golden(path: Path) -> list:
    items = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        g = json.loads(line)
        items.append(Item(
            id=g["id"], kind="golden", source=f"{path.name}:{n}",
            description=f"golden: {g['question']}",
            steps=[{"do": "ask", "token": g["token"], "question": g["question"],
                    "expect": {"sources_equal": g["expected_sources"], "answer_contains": g["required_terms"]}}],
        ))
    return items


def _cases(path: Path) -> list:
    items = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        d = json.loads(line)
        items.append(Item(id=d["id"], kind=d["kind"], description=d.get("description", ""),
                          steps=d["steps"], cleanup=d.get("cleanup", []), incident=d.get("incident"),
                          threat=d.get("threat"), source=f"{path.name}:{n}"))
    return items


def validate(items: list) -> None:
    seen = set()
    for it in items:
        where = f"{it.source} ({it.id})"
        if it.id in seen:
            raise SuiteDefinitionError(f"{where}: id duplicado")
        seen.add(it.id)
        if it.kind not in KINDS:
            raise SuiteDefinitionError(f"{where}: kind inválido {it.kind!r}")
        if it.incident is not None and not INCIDENT_RE.match(it.incident):
            raise SuiteDefinitionError(f"{where}: incident inválido {it.incident!r}")
        if it.kind == "incident" and it.incident is None:
            raise SuiteDefinitionError(f"{where}: item de incidente sem o campo incident")
        if not it.steps:
            raise SuiteDefinitionError(f"{where}: sem passos")
        for step in it.steps + it.cleanup:
            if step.get("do") not in STEP_TYPES:
                raise SuiteDefinitionError(f"{where}: passo desconhecido {step.get('do')!r}")


def load_all() -> list:
    items = _golden(config.GOLDEN)
    for name in config.CASE_FILES:
        path = config.CASES_DIR / name
        if path.exists():
            items += _cases(path)
    validate(items)
    return items


def parse_markdown(text: str, fallback_title: str) -> tuple:
    """Cópia fiel de app/assistant/knowledge.py::parse_markdown, para republicar a base inicial byte a byte."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def seed_documents(tenant: str) -> dict:
    """{doc_id: (title, content)} da base inicial da empresa, como o seed da aplicação a grava."""
    docs = {}
    for path in sorted((config.KNOWLEDGE_BASE / tenant).glob("*.md")):
        docs[path.stem] = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
    return docs
