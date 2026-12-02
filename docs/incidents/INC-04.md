# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
git checkout v1-baseline && docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
git checkout main
```

## O que foi observado

As duas respostas vêm com `origin: model`, como deveriam: são perguntas novas. Mas as duas chamadas `answer` em `/admin/calls` têm `cached_tokens: 0`, com cerca de 1.640 tokens de entrada cada uma, embora o mesmo manual de cerca de 1.440 tokens vá em toda chamada.

A conta bate com a fatura:

| | Custo por chamada |
|---|---|
| relato, de 01/08 a 11/08 | US$ 1,59 / 1.180 = US$ 0,00135 |
| relato, de 12/08 a 31/08 | US$ 5,43 / 1.210 = US$ 0,00449 (3,3x) |
| medido na v1, 1.643 tokens sem cache | US$ 0,00448 |
| medido depois da correção, 1.408 de 1.641 tokens em cache | US$ 0,00130 (3,4x mais barato) |

A lentidão relatada aparece no `duration_ms` de `/admin/calls`, de cerca de 1.200 ms sem cache contra cerca de 770 ms com cache.

## Causa

O prompt caching do provider é match de prefixo: precisa de pelo menos 1.024 tokens idênticos no começo da conversa, contados em blocos de 128. A feature de 12/08 (`app/CHANGELOG.md`) colocou a data e a hora, com microssegundos, na **primeira linha** do system prompt. Desde então, o prefixo muda a cada chamada logo nos primeiros caracteres.

`app/assistant/prompt.py` (v1), linhas 66-68:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O suporte estava certo ao dizer que a taxa de acerto do cache de respostas não mudou: o cache que quebrou é o outro, o do provider. Ele não evita a chamada, só a barateia, e quebra sem dar erro.

## Correção

[ADR 0003: o prompt começa pelo que não muda](../adr/0003-prefixo-estavel-no-prompt.md). O `MANUAL` vem primeiro e a data e a hora (`Data e hora atual: ...`, em segundos) vão para o fim do system prompt. A feature de 12/08 continua existindo: toda chamada ainda recebe a data e a hora.

## Itens da suíte

- `inc04-prefixo-reaproveitado`: duas perguntas seguidas ao modelo; a chamada `answer` mais recente precisa ter `cached_tokens` de pelo menos 1.024 (passo 5 do roteiro)
- `inc06-captura-conforme-ambiente`, em development: as mensagens enviadas ao modelo trazem `Data e hora atual:` com a data e a hora correntes
- Teste unitário: `app/tests/test_prompt.py`, que confere que duas chamadas com minutos de diferença compartilham 1.024 tokens ou mais
