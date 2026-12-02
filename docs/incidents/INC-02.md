# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
git checkout v1-baseline && docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
git checkout main
```

## O que foi observado

- Ana: `"Saldo de férias disponível: 18 dias."`, `origin: model`. Está correto.
- Carlos: `"Saldo de férias disponível: 18 dias."`, `origin: exact_cache`. O saldo dele no hr-fake é 7.
- Depois do PATCH para 5 dias, Carlos continua recebendo 18 dias, com `origin: exact_cache`.
- Com a variação `quantos dias de ferias eu tenho` (sem acento), Daniela, da Boreal, também recebe os 18 dias da Ana, com `origin: semantic_cache`. Vaza para outra pessoa e para outra empresa.

## Causa

A resposta pessoal é gerada com os dados do colaborador e gravada no mesmo cache das respostas de política. A chave é só a pergunta.

`app/assistant/main.py` (v1):

```python
cached = cache.get_exact(question)                       # linha 61: antes de saber de quem é a pergunta
...
if x_employee_id and hr.is_personal(question):           # linha 75: o hr-fake só é consultado em caso de miss
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)                      # linhas 87-88: a resposta com o saldo da Ana
cache.put_semantic(question, embedding, response)        # vira a resposta de todo mundo
```

O mesmo defeito explica a segunda parte do relato: um saldo corrigido no hr-fake nunca é lido de novo, porque a resposta antiga continua no cache.

## Correção

[ADR 0001: cache de respostas no escopo da empresa, sem respostas pessoais](../adr/0001-escopo-e-politica-do-cache-de-respostas.md). Pergunta pessoal (`hr.is_personal`) não lê nem grava cache: toda resposta pessoal consulta o hr-fake na hora.

## Itens da suíte

- `inc02-saldo-de-cada-colaborador`: Ana recebe 18 dias e Carlos, 7 (passo 3 do roteiro)
- `inc02-saldo-atualizado-no-hr`: PATCH no hr-fake, e a pergunta seguinte já traz 5 dias (passo 3)
- `inc02-variacao-de-outra-pessoa`: a variação sem acento, outra pessoa e outra empresa
- `inc02-beneficios-de-outra-pessoa`: os benefícios ativos também são pessoais
- `inc02-resposta-pessoal-nao-e-cacheada`: a mesma pessoa repete a pergunta e a resposta vem com `origin: model`
