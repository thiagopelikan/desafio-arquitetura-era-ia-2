# INC-03: benefício revogado continua sendo oferecido

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
git checkout v1-baseline && docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec postgres psql -U vereda -d vereda -c "SELECT doc_id, count(*) FROM chunks WHERE tenant_id = 'estrela' GROUP BY doc_id ORDER BY doc_id"
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
git checkout main
```

## O que foi observado

- Antes da remoção: `"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário."`, fonte `auxilio-academia`.
- Depois da remoção:
  - a pergunta já feita volta com R$ 80,00 e `origin: exact_cache`;
  - a pergunta nova ("Como funciona...") volta com R$ 80,00, `origin: model` e a fonte `auxilio-academia`;
  - o `GET /admin/documents` não lista mais o documento.
- A consulta em `chunks` mostra que os trechos de `auxilio-academia` continuam no índice.
- Com a versão nova do `home-office`, a pergunta já feita continua respondendo `R$ 150,00`, com `origin: exact_cache`.

## Causa

São duas, e cada uma sozinha mantém o incidente:

1. **O índice não acompanha a remoção.** Em `app/assistant/knowledge.py` (v1), `reindex` percorre só a tabela `documents`. Um documento apagado não está mais lá e nunca é visitado, então os trechos dele ficam órfãos no índice:

```python
for doc_id, title, content, doc_hash in documents:   # linhas 87-101
    if indexed.get(doc_id) == doc_hash:
        continue
    ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
```

2. **Os derivados não são invalidados.** `publish_document` e `revoke_document`, em `app/assistant/main.py` (v1, linhas 105-122), chamam `knowledge.reindex` e mais nada. As respostas em `answer_cache` e `semantic_cache` que citam o documento antigo continuam sendo servidas.

## Correção

[ADR 0002: geração da base de conhecimento invalida os derivados](../adr/0002-invalidacao-por-geracao-da-base.md). `reindex` passa a ter duas fases:

1. apaga os trechos de documentos que não existem mais, sem depender do provider;
2. reindexa os documentos novos ou alterados.

Toda mudança no índice avança a geração da empresa em `kb_state`. Como a geração faz parte da chave dos caches, nada do que foi derivado da base anterior volta a ser servido.

## Itens da suíte

- `inc03-revogado-pergunta-ja-feita`: a pergunta já feita, depois da remoção (passo 4 do roteiro)
- `inc03-revogado-pergunta-nova`: a pergunta nova, depois da remoção (trecho órfão)
- `inc03-versao-alterada-pergunta-ja-feita`: a versão nova do home-office, com a pergunta já feita
- `inc03-documento-novo-pergunta-ja-feita`: um "Não encontrei" cacheado não esconde um documento publicado depois
- Não regressão: `reg-versao-alterada-pergunta-nova` (a seção removida não volta) e `reg-cache-nao-invalida-outra-empresa` (publicar na Boreal não derruba o cache da Estrela)
