# 0003. O prompt começa pelo que não muda

- Status: aceita
- Data: 2026-12-02
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O provider cobra 10% do preço de entrada pelos tokens que reaproveita do cache de prompt. O reaproveitamento é por prefixo: pelo menos 1.024 tokens idênticos no começo, em blocos de 128, com validade de 5 minutos.

O manual de atendimento (`MANUAL`, cerca de 1.440 tokens) é igual em toda chamada. Desde 12/08, porém, a primeira linha do system prompt era `Data e hora atual: <isoformat com microssegundos>`. O prefixo mudava em toda chamada, `cached_tokens` ficou em 0 e o custo por chamada subiu 3,3x (US$ 0,00135 → US$ 0,00449).

A feature de 12/08 é requisito de produto: o modelo precisa receber a data e a hora atuais em toda chamada.

## Opções consideradas

1. Tirar a data do prompt. Quebra a feature de 12/08.
2. Arredondar a data para o dia ou a hora. O prefixo ainda muda na virada, prazos que dependem da hora ficam errados e o problema volta no primeiro arredondamento mais fino.
3. **Ordem estável:** `MANUAL` primeiro, data e hora no fim do system prompt, e a pergunta e o contexto na mensagem do usuário.

## Decisão

Opção 3. `system_prompt(now)` devolve `MANUAL + "\nData e hora atual: <isoformat em segundos>\n"`, e a mensagem do usuário continua `TASK: answer / QUESTION / EMPRESA / CONTEXT`.

Na serialização do provider (`<|system|>\n...`), os 5.771 caracteres anteriores à data são iguais em toda chamada (cerca de 1.442 tokens). O prefixo comum chega a 1.408 tokens reaproveitados (11 blocos de 128), medidos em `/admin/calls`.

## Consequências

- O custo por chamada `answer` cai de cerca de US$ 0,0045 para cerca de US$ 0,0013, e a latência medida no provider cai de cerca de 1.200 ms para cerca de 770 ms.
- A regra vale para qualquer mudança futura no prompt: o que varia por chamada (data, empresa, pergunta, contexto) vai depois do bloco estático. Um teste unitário (`app/tests/test_prompt.py`) protege a ordem sem depender do ambiente.
- Mudar o `MANUAL` invalida o cache do provider por 5 minutos. É esperado.
- O que vigiar: `gen_ai.usage.cache_read.input_tokens` no span `chat`. Se cair a 0, a ordem foi quebrada.

## Evidência

- `inc04-prefixo-reaproveitado`: depois do reset do provider, duas perguntas seguidas ao modelo; a chamada `answer` mais recente tem `cached_tokens >= 1024` (passo 5 do roteiro).
- `app/tests/test_prompt.py`, `test_date_and_time_are_still_sent`: toda chamada leva `Data e hora atual`. O teste roda sem ambiente.
- `inc06-captura-conforme-ambiente`:
  - em development, `gen_ai.input.messages` traz `Data e hora atual: AAAA-MM-DDTHH:MM`, e o item confere que a data é a de hoje, com tolerância de um dia;
  - em production, que é o padrão do gate, o mesmo item prova o contrário: o trace não guarda conteúdo.
- Pela borda: `curl -s "localhost:8090/admin/calls?last=10"` mostra `"cached_tokens": 1408` na segunda chamada `answer`.
