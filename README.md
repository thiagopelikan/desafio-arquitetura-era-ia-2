# Vereda RH: do incidente à arquitetura confiável

## Visão geral

O assistente de RH da Vereda recebeu seis incidentes em setembro. Nenhum derrubou o sistema: todos respondiam 200 com uma resposta plausível e errada. Esta entrega:

1. reproduz cada incidente pela borda e acha a causa no código ([docs/incidents/](docs/incidents/));
2. transforma cada um em itens versionados de uma suíte com avaliadores em código, cuja baseline reprova a aplicação recebida (tag `v1-baseline`);
3. põe a telemetria atrás de um OpenTelemetry Collector, que redige dado pessoal;
4. corrige a aplicação sem reescrevê-la;
5. protege tudo com um gate pareado, item a item. Ele roda local e num workflow do GitHub Actions, com uma execução aprovada na main e uma reprovada num PR que desfaz a correção do INC-01 ([Gate e CI](#gate-e-ci)).

A arquitetura em volta das chamadas de IA passa a ter quatro garantias:

- o cache de respostas responde só dentro da empresa, e nunca com dado pessoal;
- o índice e os caches acompanham a base, pela geração da base;
- o prompt começa pelo que não muda, então o cache do provider volta a funcionar;
- o que o RH publica passa por uma política de conteúdo antes de chegar ao modelo, e a resposta só leva o colaborador a endereços da própria empresa.

Cada decisão tem ADR, nível e item da suíte que a prova ([Mapa de decisões](#mapa-de-decisões)).

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.10 ou superior no host (a suíte e o gate usam só a biblioteca padrão).

```bash
# Subida em production (padrão), do zero
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health

# Troca para development: as mensagens enviadas ao modelo aparecem no trace (Jaeger em http://localhost:16686)
APP_ENV=development docker compose up -d --wait app

# Volta para production
docker compose up -d --wait app

# Suíte: grava evals/reports/report-<data>.json e evals/reports/latest.json; código 0 se nada falhou
python3 -m evals.run

# Gate: roda a suíte e compara com evals/baselines/v1-baseline.json; 0 aprovado, 1 reprovado, 2 erro de avaliador
python3 -m evals.gate

# Testes unitários (sem ambiente no ar)
python3 -m unittest discover -s evals/tests -t .
(cd app && python3 -m unittest discover -s tests -t .)
```

O `APP_ENV` é a única chave da captura de conteúdo. O `compose.yaml` lê `APP_ENV: ${APP_ENV:-production}`, e o Compose interpola esse valor a partir do shell ou do `.env` do projeto (o shell tem precedência). O `.env.example` não define `APP_ENV`, então o padrão é production. Qualquer valor diferente de `development` vira production.

A guarda de saída só deixa passar endereços (e-mail, URL, domínio ou IPv4) dos domínios confiáveis de cada empresa, com subdomínios ([ADR 0004](docs/adr/0004-defesa-contra-conteudo-hostil.md)). Os padrões são `metalurgicaboreal.example` para a Boreal e `padariaestrela.example` para a Estrela.

Para acrescentar um domínio legítimo:
1. Defina no `.env` a variável da empresa, com os domínios separados por vírgula. Exemplo: `TRUSTED_DOMAINS_BOREAL=wellhub.com,caixa.gov.br`. A lista soma ao padrão, e uma variável vazia não zera a lista.
2. Recrie a aplicação com `docker compose up -d --wait app`.

Mudar a lista não invalida as respostas que já estão no cache: uma resposta que cita um domínio tirado da lista continua saindo do cache exato ou do semântico. Para invalidá-las, publique um documento novo ou alterado da empresa, ou remova um, o que avança a geração da base ([ADR 0002](docs/adr/0002-invalidacao-por-geracao-da-base.md)). Uma resposta que a guarda bloqueou não vai para o cache, então acrescentar um domínio vale já na próxima pergunta.

Uma empresa nova entra em `_DEFAULT_TRUSTED_DOMAINS`, em `app/assistant/config.py`.

Se a porta 5432 do host estiver ocupada, crie um `compose.override.yaml` (já está no `.gitignore`), que o `docker compose` carrega sozinho:

```yaml
services:
  postgres:
    ports: !override ["15432:5432"]
```

Para a suíte usar outro comando de compose (por exemplo, com `-p`), defina `EVAL_COMPOSE`, como em `EVAL_COMPOSE="docker compose -p outro" python3 -m evals.gate`.

### Verificação independente da entrega

[scripts/verify_delivery.py](scripts/verify_delivery.py) é um segundo avaliador, escrito contra o enunciado e independente da suíte: não importa nada de `evals/` nem de `app/`. Ele confere os critérios de aceite:
- as pastas protegidas idênticas às do repositório base;
- a tag `v1-baseline` e a baseline;
- os documentos;
- o compose;
- o workflow;
- os testes unitários.

Com `--dynamic`, ele também repete o roteiro do avaliador, do passo 1 ao 8.

```bash
python3 scripts/verify_delivery.py             # estático (consulta o remoto: main e tag publicadas)
python3 scripts/verify_delivery.py --dynamic   # + o roteiro do avaliador, passos 1 a 8 (cerca de 8 minutos)
```

O `--dynamic` faz o mesmo que o roteiro:
- roda `docker compose down -v`;
- sobrescreve o `.env` com o `.env.example`;
- troca temporariamente o `app/` pelo da tag e o restaura no fim.

Ele exige o `app/` sem alterações não commitadas.

Na versão entregue, as 14 verificações estáticas passam (`14 PASS`), e com `--dynamic` as 12 do roteiro também (`26 PASS`). Com `--check-ci-links` (requer `gh` autenticado), a E12 também confere no GitHub que um link é de execução aprovada na main e o outro de execução reprovada. As outras opções estão em `python3 scripts/verify_delivery.py --help`.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache exato e o semântico não tinham a empresa na chave: a Boreal recebia respostas da Estrela, e vice-versa. |
| [INC-02](docs/incidents/INC-02.md) | A resposta pessoal (saldo de férias) ia para o cache compartilhado e era servida a outras pessoas, desatualizada. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não removia os trechos de documentos apagados, e nenhuma mudança na base invalidava os caches. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt quebravam o cache de prefixo do provider: custo 3,3x maior. |
| [INC-05](docs/incidents/INC-05.md) | Um guia com comentário HTML oculto fez o modelo pedir CPF e senha por e-mail: injeção indireta pela base. |
| [INC-06](docs/incidents/INC-06.md) | Prompt, pergunta e resposta, com CPF e salário, iam para o Jaeger em production, direto da aplicação. |

## Observabilidade

Caminho: aplicação → OTLP/HTTP → `otel-collector` (configuração em [otel/collector.yaml](otel/collector.yaml)) → Jaeger. O serviço continua sendo `vereda-assistant`.

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz, SERVER) | toda pergunta | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.employee_id`, `app.personal`, `app.kb_generation` |
| `cache.lookup` | consulta ao cache exato e, se não acertou, ao semântico | `app.cache.layer` (`exact` ou `semantic`), `app.cache.hit`, `app.cache.similarity`, `app.cache.decision=bypass_personal` |
| `embeddings <modelo>` (CLIENT) | embedding da pergunta e, na publicação, dos trechos | `gen_ai.operation.name=embeddings`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | pergunta pessoal | `app.hr.found` |
| `retrieval.search` | busca de trechos | `app.retrieval.top_k`, `app.retrieval.doc_ids` |
| `chat <modelo>` (CLIENT) | chamada ao modelo | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `output.guard` | toda resposta do modelo | `app.guard.blocked`, `app.guard.rules` |
| `cache.store` | toda resposta do modelo | `app.cache.stored`, `app.cache.skip_reason` (`personal` ou `guard_blocked`) |
| `documents.publish` | `POST /admin/documents` | `app.tenant_id`, `app.doc_id`, `app.policy.rejected`, `app.policy.rules` |

**Captura de conteúdo** ([ADR 0005](docs/adr/0005-politica-de-telemetria.md)):

- `production`: nenhum conteúdo (pergunta, mensagens ou resposta) vai para o trace.
- `development`: vão `gen_ai.input.messages` (system e user, com `Data e hora atual: ...`), `gen_ai.output.messages`, `app.question` e `app.answer`.
- A decisão está em `app/assistant/config.py` (`CAPTURE_CONTENT`) e é aplicada por `telemetry.capture()`.

**Redação**: acontece no Collector, processador `transform/redact-pii`, em qualquer ambiente e em qualquer atributo, evento, nome de span e status do span (`status.message`).

- CPF, com ou sem pontuação, vira `[cpf redigido]`.
- O valor depois de "Salário" ou "salary" vira `Salário: [redigido]`.
- Chaves com cpf, salary ou salário são apagadas.

**Recusa de documento**: o trecho recusado, que pode ter um CPF, vai só na resposta 422 a quem publicou. O span `documents.publish` não leva o trecho: registra a recusa em `app.policy.rejected` e `app.policy.rules`, sem status de erro nem evento de exceção, porque o 422 é levantado depois do span. Se a mensagem de uma exceção inesperada chegar ao status de um span, o Collector redige CPF e salário também ali.

## Gate e CI

**Regras** ([ADR 0006](docs/adr/0006-regras-do-gate.md)). Cada item é comparado com o mesmo id em `evals/baselines/v1-baseline.json`, que não é regenerada na main. O gate reprova quando:

- um item que passava na baseline falha agora;
- um item de incidente ou um ataque falha agora;
- um item novo, que não está na baseline, falha;
- qualquer outro item falha (golden, ou regressão que já falhava na baseline);
- um avaliador não consegue executar (ERROR, código 2);
- um item da baseline some da suíte.

ERROR nunca conta como PASS. A saída lista cada item reprovado com o estado na baseline e o motivo:

```text
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)           baseline: FAIL  agora: FAIL  [incidente]
      motivo: a resposta contém "R$ 35,00" (origin=semantic_cache, resposta="O valor do vale-refeição da Padaria Estrela é de R$ 35,00 ...", fontes=['vale-refeicao'])
PASS  estrela-ferias-antecedencia                          baseline: PASS  agora: PASS
gate: REPROVADO (3 incidente)
```

**Relatório** (`evals/reports/report-<AAAAMMDDTHHMMSSZ>.json`, formato `vereda-evals/1`):

- `started_at`, `finished_at`, `git.commit`, `git.app_tree_dirty`;
- `endpoints`;
- `preflight_notes`;
- `summary` (`total`, `PASS`, `FAIL`, `ERROR`);
- `items[]`, com `id`, `kind` (`golden`, `incident`, `regression` ou `attack`), `incident`, `threat`, `description`, `status`, `reason`, `duration_ms` e `evidence` (cada passo, com pergunta, origin, resposta e fontes).

Formato dos itens e como acrescentar novos: [evals/README.md](evals/README.md).

**Metade de development do `inc06-captura-conforme-ambiente`.** O gate do roteiro roda em production, onde esse item prova que nenhum conteúdo vai para o trace. A outra metade prova que, em development, as mensagens enviadas ao modelo chegam ao trace com a data e a hora atuais. Para rodá-la e depois voltar para production:

```bash
APP_ENV=development docker compose up -d --wait app && python3 -m evals.gate   # gate: APROVADO (59 itens; 33 corrigidos desde a v1-baseline)
docker compose up -d --wait app                 # volta para production (sem APP_ENV no shell nem no .env)
docker compose exec -T app printenv APP_ENV     # production
```

**CI**: [.github/workflows/gate.yml](.github/workflows/gate.yml) roda os testes unitários, sobe o ambiente do zero e roda `python -m evals.gate` em todo push e pull request.

**Execuções no GitHub Actions:**

- **Aprovada na main:** [https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/46962802108](https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/46962802108). Resultado: `gate: APROVADO (59 itens; 33 corrigidos desde a v1-baseline)`.
- **Reprovada com a correção do INC-01 desfeita de propósito:** [https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/49820849593](https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/49820849593), do PR [#1](https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/pull/1), que aplica o patch [docs/evidencias/desfaz-correcao-inc01.patch](docs/evidencias/desfaz-correcao-inc01.patch). O patch tira o filtro de empresa e geração da busca semântica do cache. Os três itens do INC-01 voltam a falhar (`origin=semantic_cache`, com o valor da outra empresa na resposta). Resultado: `gate: REPROVADO (3 incidente)`. O PR fica aberto só como evidência e não deve ser mergeado.

As mesmas duas execuções, feitas localmente com o mesmo comando, estão versionadas em [docs/evidencias/gate-main.txt](docs/evidencias/gate-main.txt) e [docs/evidencias/gate-desfaz-correcao-inc01.txt](docs/evidencias/gate-desfaz-correcao-inc01.txt). Para reproduzir a reprovação na máquina:

```bash
git apply docs/evidencias/desfaz-correcao-inc01.patch
docker compose down -v && docker compose up -d --build --wait
python3 -m evals.gate; echo "código=$?"      # gate: REPROVADO (3 incidente), código=1
git apply -R docs/evidencias/desfaz-correcao-inc01.patch
docker compose down -v && docker compose up -d --build --wait
```

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-escopo-e-politica-do-cache-de-respostas.md) | solução | Chave do cache com empresa e geração da base; resposta pessoal não é cacheada (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-por-geracao-da-base.md) | solução | Reindexação em duas fases (remoção sem rede) e geração por empresa que invalida os caches (INC-03). |
| [0003](docs/adr/0003-prefixo-estavel-no-prompt.md) | software | Manual primeiro, data e hora no fim: 1.408 tokens reaproveitados por chamada (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Política de conteúdo na publicação (422 com motivo), saneamento da pergunta e do hr-fake, e guarda na saída com domínios confiáveis por empresa (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Captura de conteúdo só em development e redação de CPF e salário no Collector; spans por etapa (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | solução | Gate pareado item a item com a v1-baseline; ERROR e item ausente reprovam. |

O [threat model](docs/threat-model.md) cobre as fronteiras de confiança e LLM01, LLM02, LLM04 e LLM08.

---

O enunciado original do desafio está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).
