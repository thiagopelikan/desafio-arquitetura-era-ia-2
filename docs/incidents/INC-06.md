# INC-06: CPF e salário na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
# Árvore inteira da tag: o compose da v1 não tem Collector e a aplicação exporta direto para o Jaeger.
git checkout v1-baseline && docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
docker compose config | grep -n -E 'APP_ENV|OTEL_EXPORTER'
git checkout main
```

## O que foi observado

- A resposta vem com `origin: model`, porque é uma pergunta pessoal nova. O CPF e o salário da Ana aparecem no Jaeger, no atributo `app.prompt` do span `ask`.
- A pergunta (`app.question`) e a resposta (`app.answer`) também aparecem, com `APP_ENV=production`.
- O trace tem um span só (`ask`): não dá para saber se a resposta veio do cache, da busca ou do modelo, nem quantos tokens custou.
- A aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`): não existe nenhum ponto entre a aplicação e o backend onde redigir.

## Causa

`app/assistant/main.py` (v1), sem consultar o ambiente:

```python
span.set_attribute("app.question", question)                  # linha 59
span.set_attribute("app.prompt", messages[1]["content"])      # linha 91: contém o bloco do colaborador
span.set_attribute("app.answer", answer)                      # linha 92
```

`app/assistant/prompt.py` (v1), `employee_block`:

```python
f"CPF: {employee['cpf']}\n"
f"Salário: {employee['salary']}\n"
```

- `app/assistant/main.py` (v1), linhas 59 e 91-92: `app.question`, `app.prompt` (`messages[1]["content"]`) e `app.answer` são gravados sempre, sem consultar o `APP_ENV`.
- `app/assistant/prompt.py` (v1), linhas 71-79: `employee_block` põe `CPF:` e `Salário:` no contexto da pergunta pessoal. É exatamente o texto que vira `app.prompt`.
- `compose.yaml` (v1): `OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`.
- `APP_ENV: production` fixo em `environment:`, que tem precedência sobre o `.env`: não existe outro ambiente.

## Correção

[ADR 0005: telemetria com captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria.md):

- A aplicação decide o que capturar numa chave só, `APP_ENV`: production não captura conteúdo nenhum e development captura as mensagens enviadas ao modelo.
- Todo trace passa pelo `otel-collector`, que redige CPF e salário de qualquer atributo, evento, nome de span e status antes do Jaeger.
- Cada etapa (cache, busca, modelo) vira um span, e o do modelo segue as GenAI semantic conventions.

## Itens da suíte

- `inc06-sem-dado-pessoal-no-jaeger`: depois de uma pergunta pessoal, a mesma busca do roteiro na API do Jaeger não encontra CPF nem salário
- `inc06-captura-conforme-ambiente`: em production, nenhum conteúdo; em development, as mensagens com a data e a hora
- `inc06-collector-redige-dado-pessoal`: um span com CPF e salário, emitido no endpoint OTLP da aplicação, chega redigido ao Jaeger
- `obs-trace-por-etapa` e `obs-atributos-genai`: os spans por etapa e os atributos `gen_ai.*`
