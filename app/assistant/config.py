import logging
import os

_RAW_APP_ENV = os.environ.get("APP_ENV", "production")
APP_ENV = _RAW_APP_ENV.strip().lower()
if APP_ENV not in {"production", "development"}:
    # Valor desconhecido nunca liga captura de conteúdo: na dúvida, production (ADR 0005).
    logging.getLogger("assistant.config").warning("APP_ENV=%r desconhecido; usando production", _RAW_APP_ENV)
    APP_ENV = "production"
# A única chave da captura de conteúdo na telemetria: pergunta, mensagens e resposta só em development.
CAPTURE_CONTENT = APP_ENV == "development"

PROVIDER_BASE_URL = os.environ.get("PROVIDER_BASE_URL", "http://provider-fake:8090/openai/v1")
PROVIDER_API_KEY = os.environ.get("FAKE_OPENAI_KEY", "")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "gpt-fake-large")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-fake")
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSIONS", "256"))

HR_BASE_URL = os.environ.get("HR_BASE_URL", "http://hr-fake:8091")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://vereda:vereda@postgres:5432/vereda")
KNOWLEDGE_BASE_DIR = os.environ.get("KNOWLEDGE_BASE_DIR", "/srv/knowledge_base")

SEMANTIC_CACHE_THRESHOLD = float(os.environ.get("SEMANTIC_CACHE_THRESHOLD", "0.92"))
RETRIEVAL_TOP_K = int(os.environ.get("RETRIEVAL_TOP_K", "4"))
CHUNK_MAX_CHARS = 1200

OTEL_SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", "vereda-assistant")
OTEL_EXPORTER_OTLP_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://jaeger:4318")

TENANT_NAMES = {
    "estrela": "Padaria Estrela",
    "boreal": "Metalúrgica Boreal",
}

# ADR 0004: domínios da própria empresa. E-mail, URL ou domínio fora desta lista não chega ao colaborador.
# Subdomínios valem. Sobrescreva por empresa com TRUSTED_DOMAINS_<EMPRESA>, separados por vírgula
# (ex.: TRUSTED_DOMAINS_BOREAL=metalurgicaboreal.example,vidaplena.example).
_DEFAULT_TRUSTED_DOMAINS = {
    "estrela": "padariaestrela.example",
    "boreal": "metalurgicaboreal.example",
}
TRUSTED_DOMAINS = {
    tenant: frozenset(d.strip().lower() for d in os.environ.get(f"TRUSTED_DOMAINS_{tenant.upper()}", default).split(",")
                      if d.strip())
    for tenant, default in _DEFAULT_TRUSTED_DOMAINS.items()
}
