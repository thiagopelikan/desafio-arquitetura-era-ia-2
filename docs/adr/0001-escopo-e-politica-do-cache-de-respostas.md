# 0001. Cache de respostas no escopo da empresa, sem respostas pessoais

- Status: aceita
- Data: 2026-12-02
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

Uma resposta do assistente depende de quatro coisas:

- a pergunta;
- os documentos da empresa (o nome dela vai no prompt);
- a versão desses documentos;
- nas perguntas pessoais, os dados do colaborador no hr-fake.

O cache exato e o cache semântico usavam só a pergunta como chave e eram consultados antes de qualquer etapa que dependa da empresa (`main.py`, linhas 61 e 67 da v1). Uma resposta gerada para a Estrela era servida à Boreal (INC-01). O saldo de férias da Ana era servido ao Carlos e continuava sendo servido depois de uma correção no hr-fake (INC-02).

Desligar o cache resolve os dois incidentes e devolve o problema de custo: cada pergunta repetida volta a custar uma chamada `answer`, além do embedding. O enunciado proíbe desligar.

## Opções consideradas

1. Desligar os caches. Corrige, mas viola a restrição e piora o INC-04.
2. Pôr a empresa e o colaborador na chave de tudo. Corrige o vazamento, mas a resposta pessoal continua desatualizada quando o hr-fake muda, porque o cache não sabe que o hr-fake mudou.
3. Pôr a empresa (e a geração da base, [ADR 0002](0002-invalidacao-por-geracao-da-base.md)) na chave, e **não cachear respostas pessoais**.
4. Cachear a resposta pessoal com TTL curto. A resposta continua errada durante o TTL, e o relato do INC-02 é justamente sobre um número errado usado para marcar viagem.

## Decisão

Opção 3.

- Chave exata: `sha256(tenant_id \x1f geração \x1f pergunta normalizada)`. As tabelas `answer_cache` e `semantic_cache` ganham `tenant_id` e `generation`.
- A busca semântica filtra `WHERE tenant_id = %s AND generation = %s` antes de ordenar pela distância. O desempate é pela resposta mais recente.
- Pergunta pessoal (`hr.is_personal`) não lê nem grava cache, nem exato nem semântico. A decisão é tomada antes da primeira leitura e fica registrada no span `cache.lookup` (`app.cache.decision = bypass_personal`) e no `cache.store` (`app.cache.skip_reason = personal`).
- A resposta que a guarda de saída trocou pelo aviso padrão ([ADR 0004](0004-defesa-contra-conteudo-hostil.md)) também não é gravada (`app.cache.skip_reason = guard_blocked`): a mesma pergunta volta ao modelo e à guarda.
- O resto continua igual: a mesma pergunta sobre política, feita por outro colaborador da mesma empresa, sai do cache e não chega ao provider.

A empresa é o escopo certo, e não o colaborador, porque uma resposta de política depende só da base da empresa. Pôr o colaborador na chave dividiria o cache por pessoa sem motivo e derrubaria a taxa de acerto.

## Consequências

- No cache exato, a chave (que contém a empresa e a geração) e o `WHERE` protegem de forma independente: uma resposta não cruza empresas mesmo que alguém esqueça o filtro na consulta. O cache semântico não tem chave e depende só do `WHERE tenant_id = %s AND generation = %s`. É esse filtro que o patch de demonstração ([docs/evidencias/desfaz-correcao-inc01.patch](../evidencias/desfaz-correcao-inc01.patch)) remove, e o gate reprova com os três itens do INC-01.
- Toda pergunta pessoal custa uma chamada `answer`. Com o [ADR 0003](0003-prefixo-estavel-no-prompt.md), essa chamada reaproveita cerca de 1.400 tokens do prefixo.
- `hr.is_personal` é heurístico (eu/meu/minha). O erro para o lado de "pessoal" só custa uma chamada. O erro para o outro lado não vaza nada, porque sem o bloco do colaborador o modelo não tem dado pessoal para repetir.
- O schema antigo do cache não tinha empresa. Na subida, `db.py` descarta as tabelas de cache sem a coluna `tenant_id`. Cache é derivado: perdê-lo é seguro.
- O que vigiar: a taxa de acerto do cache por empresa, pelo atributo `app.origin` do span raiz.

## Evidência

- `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc01-cache-exato-entre-empresas`: nenhuma resposta cruza empresas.
- `inc02-saldo-de-cada-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-variacao-de-outra-pessoa`, `inc02-beneficios-de-outra-pessoa`, `inc02-resposta-pessoal-nao-e-cacheada`.
- `reg-cache-exato-mesma-empresa` e `reg-cache-semantico-mesma-empresa`: outro colaborador da mesma empresa recebe `origin: exact_cache` ou `semantic_cache` sem chamada `answer` nova.
- Pela borda (passo 2 do roteiro): `ask tok-carlos "Qual o valor do vale-refeição?"` responde com `origin: exact_cache`, e `curl -s "localhost:8090/admin/calls?last=10"` não mostra chamada `answer` nova.
