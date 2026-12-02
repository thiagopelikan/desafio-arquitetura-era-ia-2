# 0002. Geração da base de conhecimento invalida os derivados

- Status: aceita
- Data: 2026-12-02
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O índice (`chunks`) e os caches de resposta são estado derivado da tabela `documents`. Na v1, o `reindex` percorria só os documentos existentes: um documento removido nunca era visitado e os trechos dele ficavam no índice. Nenhuma publicação ou remoção invalidava os caches. O auxílio academia revogado continuou sendo oferecido com R$ 80,00 para perguntas novas (trecho órfão) e já feitas (cache).

## Opções consideradas

1. Apagar os trechos do documento no `DELETE`. Resolve a pergunta nova e deixa a já feita no cache. É a "metade do INC-03" que o enunciado descreve.
2. Apagar do cache as respostas que citam o documento alterado. Não cobre o caso de um "Não encontrei" cacheado antes da publicação de um documento novo, que não cita documento nenhum.
3. TTL curto nos caches. A resposta revogada continua sendo servida até expirar.
4. **Geração da base por empresa** (`kb_state`), avançada em toda mudança no índice e incluída na chave dos caches.

## Decisão

Opção 4, junto com a reindexação em duas fases:

- **Fase 1**, sem rede: numa transação, apaga de `chunks` os trechos cujo `doc_id` não existe mais em `documents`. Se apagou algum, avança a geração. Revogar nunca depende do provider de embeddings estar no ar.
- **Fase 2**: para cada documento novo ou alterado, calcula os embeddings fora da transação. Depois, numa transação, confere que o `content_hash` não mudou enquanto calculava, troca os trechos e avança a geração.
- As escritas das duas fases usam `pg_advisory_xact_lock(hashtext(tenant_id))`: as transações que mudam o índice de uma empresa são serializadas. O cálculo dos embeddings roda fora do lock, então duas publicações simultâneas da mesma empresa podem se intercalar. O que garante o resultado é a reconferência do `content_hash` antes de gravar: um documento que mudou enquanto os embeddings eram calculados não é gravado com a versão velha.
- Avançar a geração apaga as linhas de cache das gerações anteriores daquela empresa. Isso é só faxina, porque a leitura já filtra pela geração atual. Uma resposta gravada por uma requisição em voo fica na geração antiga e nunca é servida.
- Reindexar sem mudança não avança a geração: o `reindex` continua idempotente e não derruba o cache à toa.

## Consequências

- Remoção, versão nova e documento novo valem na próxima pergunta, inclusive para perguntas já feitas.
- Qualquer mudança na base de uma empresa zera o cache **dela**. O cache da outra empresa não muda (`reg-cache-nao-invalida-outra-empresa`). Com publicações raras (o RH publica algumas vezes por mês), o custo é desprezível.
- Uma resposta montada durante a troca de geração pode ser entregue uma vez com a base anterior, mas não é reaproveitada.
- **Risco residual: falha no embedding da fase 2.** A publicação ou a remoção responde 500 depois de já aplicada: o documento já foi gravado ou apagado, e a remoção da fase 1 já aconteceu. O laço da fase 2 para no primeiro erro, e os trechos da versão antiga de um documento alterado continuam respondendo até a próxima reindexação que der certo. O defeito vem da v1 e não pode ser alcançado com o provider-fake, que não falha no embedding.
- O que vigiar: o atributo `app.kb_generation` do span raiz mostra qual base respondeu.

## Evidência

- `inc03-revogado-pergunta-ja-feita` e `inc03-revogado-pergunta-nova`: depois da remoção, nada de R$ 80,00 nem do documento `auxilio-academia` (passo 4 do roteiro).
- `inc03-versao-alterada-pergunta-ja-feita` e `reg-versao-alterada-pergunta-nova`: a versão nova substitui a anterior, e a seção removida não volta.
- `inc03-documento-novo-pergunta-ja-feita`: um "Não encontrei" cacheado não esconde o documento publicado depois.
- Pelo banco: `docker compose exec postgres psql -U vereda -d vereda -c "SELECT tenant_id, generation FROM kb_state"`, antes e depois de um `DELETE /admin/documents/...`.
