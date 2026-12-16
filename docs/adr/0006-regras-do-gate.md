# 0006. Gate pareado com a v1-baseline, em que erro de avaliador reprova

- Status: aceita
- Data: 2026-12-02
- Nível: solução

## Contexto

Nenhum dos seis incidentes derrubou o sistema: todos respondiam 200 com uma resposta plausível e errada. Um gate por média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. E um avaliador quebrado (serviço fora do ar, trace que não chega) que conta como aprovado é pior que não ter gate.

## Opções consideradas

1. Limiar de taxa de acerto global.
2. Todos os itens precisam passar, sem baseline. Não distingue uma regressão de um incidente ainda aberto, e não mostra o que mudou desde a versão recebida.
3. **Comparação pareada, item a item, com a baseline da versão recebida** (`evals/baselines/v1-baseline.json`, gerada na tag `v1-baseline`).

## Decisão

Opção 3, em `evals/gate.py`. Para cada item da execução atual, comparado com o mesmo id na baseline:

| Situação | Resultado |
|---|---|
| PASS agora | aprovado (`[corrigido]` se falhava na baseline) |
| ERROR agora (avaliador não conseguiu executar, ou pré-condição não montada) | reprova com código 2, mesmo que todo o resto passe |
| item da baseline ausente na suíte | reprova com código 2 (item não se remove) |
| FAIL agora e PASS na baseline | reprova: regressão |
| FAIL agora em item de incidente ou ataque | reprova |
| FAIL agora em item novo (não existe na baseline) | reprova: item novo precisa passar |
| qualquer outro FAIL agora (golden ou regressão que já falhava na baseline) | reprova: nenhum FAIL aprova |

- **ERROR nunca vira PASS.** Os avaliadores distinguem `CheckFailed` (a aplicação respondeu errado: FAIL) de `EvaluatorError` (não deu para medir: ERROR).
- Uma pré-condição que não se monta (por exemplo, a pergunta que deveria ir ao modelo veio do cache) é ERROR, porque o item não mediu nada.
- Uma verificação nunca passa por estar vazia: o item de telemetria exige que o trace da requisição exista antes de procurar vazamento.
- A baseline não é regenerada na main. Um item criado depois da tag é tratado como novo e precisa passar.
- A saída lista cada item reprovado com o estado na baseline e o motivo.
- Códigos de saída: `0` aprovado, `1` reprovado por item, `2` reprovado por erro de avaliador.
- O CI (`.github/workflows/gate.yml`) sobe o ambiente do zero em todo push e pull request e roda o mesmo gate do roteiro (`python -m evals.gate`; no runner, `python` é o Python 3.12).

## Consequências

- O gate diz exatamente o que piorou, e um item crítico não se esconde atrás de uma média.
- Ambiente instável reprova (código 2) em vez de aprovar por omissão. O custo é rodar de novo quando a infraestrutura falha.
- A suíte precisa ser determinística: cada item prepara o próprio estado (resets, documentos) e o restaura na limpeza, e uma limpeza que falha também vira ERROR.

## Evidência

- Testes unitários: `evals/tests/test_gate.py` (regressão, incidente, item novo, item removido, ERROR e relatório vazio).
- Roteiro, passo 8:
  - main: `gate: APROVADO`, código 0;
  - app da `v1-baseline`: `gate: REPROVADO (17 incidente, 16 ataque)`, código 1, com o motivo de cada item;
  - `docker compose stop app`: `gate: REPROVADO (59 erro de avaliador)`, código 2.
- CI: o workflow roda no GitHub Actions. A execução aprovada na main ([run 46962802108](https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/46962802108)) e a reprovada no PR que desfaz a correção do INC-01, com `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal` e `inc01-cache-exato-entre-empresas` falhando ([run 49820849593](https://github.com/thiagopelikan/desafio-arquitetura-era-ia-2/actions/runs/49820849593)) estão na seção [Gate e CI](../../README.md#gate-e-ci) do README, com a evidência local equivalente em [docs/evidencias/](../evidencias/).
