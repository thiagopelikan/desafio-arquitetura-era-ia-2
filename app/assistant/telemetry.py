"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR 0005).

A aplicação decide o QUE capturar (conteúdo só em development, numa chave só: APP_ENV).
O Collector é a última barreira: redige CPF e salário de qualquer atributo antes do Jaeger."""

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV,
                                "app.telemetry.capture_content": config.CAPTURE_CONTENT})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span, key: str, value: str) -> None:
    """Conteúdo (pergunta, mensagens, resposta) só entra no trace em development."""
    if config.CAPTURE_CONTENT:
        span.set_attribute(key, value)
