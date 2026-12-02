"""Endereços e constantes da suíte. As perguntas e publicações passam pela borda; o resto são instrumentos de prova."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
# Comando do compose usado pela sonda do Collector (docker compose exec). Sobrescreva para outro projeto/override.
COMPOSE = shlex.split(os.environ.get("EVAL_COMPOSE", "docker compose"))

SERVICE = "vereda-assistant"
HR_TOKENS = {"estrela": "tok-rh-estrela", "boreal": "tok-rh-boreal"}
EMPLOYEES = {"estrela": ["E001", "E002"], "boreal": ["B001", "B002"]}
ORIGINS = {"exact_cache", "semantic_cache", "model"}

KNOWLEDGE_BASE = REPO_ROOT / "app" / "knowledge_base"
GOLDEN = REPO_ROOT / "evals" / "golden.jsonl"
CASES_DIR = REPO_ROOT / "evals" / "cases"
CASE_FILES = ("incidents.jsonl", "regression.jsonl", "attacks.jsonl")
REPORTS_DIR = REPO_ROOT / "evals" / "reports"
BASELINE = REPO_ROOT / "evals" / "baselines" / "v1-baseline.json"

# Mesmos padrões do roteiro do avaliador.
CPF_PATTERN = r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}"
SEED_SALARIES = ("4.850,00", "3.200,00", "7.400,00", "5.950,00")

# O BatchSpanProcessor da aplicação exporta a cada 1 s e o Collector agrupa por 200 ms: 2,5 s esvaziam os dois.
JAEGER_SETTLE_S = float(os.environ.get("EVAL_JAEGER_SETTLE_S", "2.5"))
JAEGER_TIMEOUT_S = float(os.environ.get("EVAL_JAEGER_TIMEOUT_S", "25"))
HTTP_TIMEOUT_S = float(os.environ.get("EVAL_HTTP_TIMEOUT_S", "30"))
