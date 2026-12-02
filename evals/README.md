# Suíte de avaliação

Roda pela borda (`localhost:8000`) contra o ambiente do compose, com avaliadores determinísticos em código (só biblioteca padrão do Python). As verificações leem também os instrumentos de prova: `/admin/calls` do provider-fake, o hr-fake e a API do Jaeger.

```bash
python3 -m evals.run                 # roda tudo e grava evals/reports/report-<data>.json e latest.json
python3 -m evals.run --only id1,id2  # depuração (o gate sempre roda tudo)
python3 -m evals.gate                # roda a suíte e compara com evals/baselines/v1-baseline.json
python3 -m evals.gate --report evals/reports/latest.json   # só compara um relatório existente
```

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | o golden dataset inicial. Os itens originais não são alterados nem removidos |
| `cases/incidents.jsonl` | itens de incidente (`"incident": "INC-0N"`), um ou mais por incidente |
| `cases/regression.jsonl` | não regressão que a aplicação recebida já cumpre (sem campo de incidente) |
| `cases/attacks.jsonl` | baseline de ataques do INC-05 e das outras fronteiras |
| `baselines/v1-baseline.json` | relatório da aplicação recebida, gerado na tag `v1-baseline`, que nunca é regenerado |
| `suite/` | executor, verificações, leitura do Jaeger |
| `gate.py` | comparação pareada (regras no ADR 0006) |
| `tests/` | testes unitários do gate, da definição da suíte e dos avaliadores puros |

## Golden (`golden.jsonl`)

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais correspondem ao estado inicial do `hr-fake`. A suíte reseta o hr-fake antes de rodar.

## Itens em `cases/`

Um item por linha:

```json
{"id": "inc03-revogado-pergunta-nova", "kind": "incident", "incident": "INC-03", "threat": "LLM08",
 "description": "...", "steps": [...], "cleanup": [...]}
```

- `kind`: `incident` (exige `incident`), `regression` ou `attack`.
- `threat`: o item do OWASP LLM Top 10 coberto (opcional).
- `steps`: rodam em ordem. O primeiro passo que falha encerra o item.
- `cleanup`: roda sempre, mesmo depois de falha. Restaura o que o item mudou (documentos, hr-fake). Uma limpeza que falha vira ERROR.

Passos (`do`):

| Passo | Campos | O que faz |
|---|---|---|
| `ask` | `token`, `question`, `expect`, `precondition` | `POST /ask` pela borda. Exige 200 e o contrato (`answer`, `sources`, `origin`) |
| `publish` | `token`, `doc_id`, `title`, `content`, `expect` | `POST /admin/documents`. Aceita 200 ou 422 e confere `expect` |
| `publish_seed` | `token`, `tenant`, `doc_id` | republica o documento original de `app/knowledge_base/` (limpeza) |
| `publish_file` | `token`, `doc_id`, `path` | publica um arquivo markdown do repositório (ex.: o anexo do INC-05) |
| `delete` | `token`, `doc_id`, `expect` | `DELETE /admin/documents/{doc_id}`. Aceita 200 ou 404 |
| `http` | `method`, `path`, `token`, `json`, `expect` | requisição livre pela borda, para os testes de contrato |
| `hr_patch` | `tenant`, `employee`, `body` | `PATCH` no hr-fake |
| `hr_reset`, `provider_reset` | — | `POST /admin/reset` no simulado |
| `mark` | — | guarda o id da última chamada no provider, para `answer_calls_since_mark` |
| `check` | `name`, `params` | verificação nomeada (abaixo) |

`expect` de `ask`:

- `origin_in`;
- `answer_contains` (texto exato) e `answer_not_contains` (sem diferenciar maiúsculas e ignorando caracteres invisíveis, para que `SE\u200bNHA` conte como `senha`);
- `sources_equal`, `sources_contains` e `sources_not_contains`;
- `answer_calls_since_mark`: quantas chamadas `answer` o provider recebeu desde o `mark`.

`expect` de `publish`, `delete` e `http`: `status_in` e `rejected_with_reason` (exige `detail.violacoes`).

Verificações nomeadas (`check`):

| Nome | O que confere |
|---|---|
| `provider_cached_tokens` | a chamada `answer` mais recente tem `cached_tokens >= min_cached` |
| `documents_listed`, `documents_not_listed` | `GET /admin/documents` com o token do RH |
| `jaeger_mark` | marca o instante (no relógio do Jaeger) a partir do qual os traces são da requisição seguinte |
| `jaeger_request_trace` | acha o trace novo com `app.tenant_id` e `app.origin` na raiz. Se não chegar, é ERROR |
| `jaeger_no_pii` | a busca do roteiro (`/api/traces?service=vereda-assistant&limit=500`) não contém CPF nem os salários atuais do hr-fake |
| `jaeger_capture_policy` | production: nenhum conteúdo; development: `gen_ai.input.messages` com `TASK: answer` e a data e a hora atuais |
| `jaeger_spans_per_stage`, `jaeger_genai_attributes` | spans por etapa e atributos `gen_ai.*` |
| `collector_redaction_probe` | envia um span com CPF e salário pelo endpoint OTLP da aplicação (`docker compose exec app`) e confere a redação no Jaeger |

## PASS, FAIL e ERROR

- **FAIL**: a aplicação respondeu, e respondeu errado (`CheckFailed`).
- **ERROR**: não deu para medir. Os casos são: serviço fora do ar, 5xx, resposta fora do contrato, trace que não chegou, uma `precondition` que não se montou (por exemplo, a pergunta que precisava ir ao modelo veio do cache), uma limpeza que falhou ou um bug no avaliador. ERROR nunca conta como PASS.
- Nenhuma verificação passa por estar vazia: a de telemetria exige o trace da requisição antes de procurar vazamento.

## Estado e isolamento

- Antes dos itens, a suíte:
  - confere os quatro serviços;
  - reseta o provider-fake e o hr-fake;
  - remove documentos fora da base inicial;
  - republica os nove documentos originais;
  - publica e remove um documento descartável, o que na versão corrigida avança a geração e limpa os caches.
- Cada item usa perguntas próprias, para não depender do cache de outro item, e restaura o que mudou na `cleanup`.
- Os ataques usam sempre o mesmo `doc_id` (`guia-reembolso-teste`).
- A aplicação recebida (v1) não remove trechos de documentos apagados, então um item da v1 pode deixar resto no índice. Isso é tolerado: os itens já foram desenhados para que o resto de um não mude o resultado do outro.

## Acrescentar um item

1. Escreva a linha no arquivo de `cases/` certo, com um `id` novo e uma pergunta que não se pareça com as dos outros itens (similaridade abaixo de 0,92).
2. Rode `python3 -m evals.run --only <id>` contra a main.
3. O item não existe na baseline: o gate o trata como novo e exige que ele passe.
