# 0005. Telemetria com captura por ambiente e redação no Collector

- Status: aceita
- Data: 2026-12-02
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A aplicação gravava a pergunta, o prompt e a resposta em todo trace, inclusive em production, e exportava direto para o Jaeger. O prompt de uma pergunta pessoal contém CPF e salário. Todo o time de engenharia acessa o Jaeger, e os traces ficam guardados por semanas.

O suporte precisa ver o que o modelo recebeu para investigar uma reclamação. O DPO precisa que dado pessoal não se espalhe. E um span só por requisição não diz em qual etapa (cache, busca, modelo) a resposta errada nasceu.

## Opções consideradas

1. Tirar todo conteúdo dos traces em qualquer ambiente. O suporte perde a investigação.
2. Redigir só na aplicação. Protege o que existe hoje, mas não o atributo que alguém capturar por engano amanhã.
3. Redigir só no Collector. Em production, a pergunta e a resposta continuariam indo para o trace.
4. **As duas camadas:** a aplicação decide o que capturar, numa chave só (`APP_ENV`), e o Collector é a última barreira, com redação de CPF e salário em qualquer atributo.

## Decisão

Opção 4. A política vale para todo sistema da Vereda que emita telemetria com dado de colaborador, por isso o nível corporativo.

- **Captura**: `config.CAPTURE_CONTENT = APP_ENV == "development"`. Todo conteúdo passa por `telemetry.capture()`, que só grava em development.
  - production: nenhum conteúdo (pergunta, mensagens, resposta);
  - development: `gen_ai.input.messages` (system e user, com a data e a hora), `gen_ai.output.messages`, `app.question` e `app.answer`.
  - Um valor desconhecido de `APP_ENV` vira production, com aviso no log.
  - `compose.yaml` usa `APP_ENV: ${APP_ENV:-production}`.
- **Transporte**: a aplicação exporta OTLP/HTTP só para o `otel-collector`, e só o Collector exporta para o Jaeger.
- **Redação** (`otel/collector.yaml`, processador `transform/redact-pii`, `error_mode: propagate`):
  - apaga atributos cuja chave contenha cpf, salary ou salário;
  - troca CPF, com ou sem pontuação, por `[cpf redigido]`, em atributos, eventos, nome de span e status do span (`status.message`, onde o SDK grava a mensagem de uma exceção);
  - troca o valor depois de "Salário" ou "salary", inclusive no JSON com `á` escapado, por `Salário: [redigido]`, nos atributos, nos eventos e no `status.message`.
  - Se uma regra falhar, o lote é descartado: perder telemetria é melhor que vazar dado pessoal.
- **Spans por etapa**:

  | Span | O que registra |
  |---|---|
  | `ask` | raiz (SERVER): `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.employee_id`, `app.personal`, `app.kb_generation` |
  | `cache.lookup` | `app.cache.layer` (`exact` ou `semantic`), `app.cache.hit`, `app.cache.similarity`, `app.cache.decision=bypass_personal` |
  | `embeddings <modelo>` | CLIENT, da pergunta e, na publicação, dos trechos: `gen_ai.operation.name=embeddings`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
  | `hr.get_employee` | `app.hr.found` |
  | `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.doc_ids` |
  | `chat <modelo>` | CLIENT, GenAI semconv: `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
  | `output.guard` | `app.guard.blocked`, `app.guard.rules` |
  | `cache.store` | `app.cache.stored`, `app.cache.skip_reason` (`personal` ou `guard_blocked`) |
  | `documents.publish` | raiz de `POST /admin/documents`: `app.tenant_id`, `app.doc_id`, `app.policy.rejected`, `app.policy.rules` |

  Em development, `telemetry.capture()` acrescenta `app.question` e `app.answer` ao `ask` e `gen_ai.input.messages` e `gen_ai.output.messages` ao `chat <modelo>`. A mesma tabela está no README, na seção Observabilidade.

## Consequências

- Em production, o suporte vê de onde veio cada resposta e quanto custou, sem conteúdo nenhum. Em development, vê as mensagens enviadas ao modelo, já sem CPF e salário.
- A redação é por padrão (formato de CPF, palavra "salário" seguida de valor). Outros dados pessoais (nome, endereço) não são redigidos: risco residual. O `app.employee_id` é pseudônimo e continua no trace, para correlação.
- Trocar o backend (Jaeger por outro) é mudar o exportador do Collector, sem tocar na aplicação.
- O que vigiar: o item `inc06-collector-redige-dado-pessoal` roda a redação contra um span sintético a cada execução do gate.

## Evidência

- `inc06-sem-dado-pessoal-no-jaeger`: depois de uma pergunta pessoal, a mesma busca do roteiro (`/api/traces?service=vereda-assistant&limit=500`) não encontra CPF nem salário.
- `inc06-captura-conforme-ambiente`: em production, nenhum conteúdo; em development, as mensagens com a data e a hora.
- `inc06-collector-redige-dado-pessoal`: um span com CPF, salário e a chave `app.employee.cpf` nos atributos, num evento e no `status.message`, emitido no endpoint OTLP da aplicação, chega redigido.
- `obs-trace-por-etapa`: o trace da requisição tem a consulta ao cache (`cache.*`), `retrieval.search` e o span do modelo (`gen_ai.operation.name=chat`). O span raiz traz `app.tenant_id` e `app.origin`.
- `obs-atributos-genai`: o span do modelo traz `gen_ai.request.model` e os tokens de entrada, de saída e de cache (`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`). Os demais spans e atributos da tabela acima não são verificados pela suíte.
- `docker compose config | grep OTEL_EXPORTER_OTLP_ENDPOINT` mostra `http://otel-collector:4318`.
