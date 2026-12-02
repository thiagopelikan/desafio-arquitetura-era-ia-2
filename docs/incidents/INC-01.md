# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
git checkout v1-baseline && docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask tok-ana "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
git checkout main
```

## O que foi observado

- Ana (Estrela): `"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado."`, fonte `vale-refeicao`, `origin: model`.
- Bruno (Boreal): a **mesma resposta**, com a fonte `vale-refeicao` (que não existe na base da Boreal) e `origin: semantic_cache`.
- `/admin/calls`: nenhuma chamada `answer` depois da pergunta do Bruno. O modelo nunca viu a pergunta dele; o filtro por empresa da busca, que o suporte conferiu, nem chegou a rodar.
- O sentido inverso, que o relato também pergunta ("quem está recebendo a nossa?"), acontece igual: Daniela (Boreal) pergunta o valor do vale-alimentação e Ana recebe `R$ 900,00 ... Metalúrgica Boreal` com `origin: semantic_cache`. Com a frase idêntica, o vazamento vem do cache exato (`origin: exact_cache`).

## Causa

O cache é consultado antes de qualquer coisa que dependa da empresa, e a chave dele não contém a empresa.

`app/assistant/cache.py` (v1):

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()   # só a pergunta
...
def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    ...
        "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
        "ORDER BY embedding <=> %s::vector LIMIT 1"                    # sem filtro por empresa
```

`app/assistant/main.py` (v1), linhas 61 e 67: `cache.get_exact(question)` e `cache.get_semantic(embedding)` rodam antes de `retrieval.search(tenant_id, ...)`. A resposta já vem pronta, com o nome da outra empresa e o documento dela.

## Correção

[ADR 0001: cache de respostas no escopo da empresa, sem respostas pessoais](../adr/0001-escopo-e-politica-do-cache-de-respostas.md). A chave exata e a busca semântica passam a ser feitas no escopo `(empresa, geração da base)`. O cache continua servindo outro colaborador da mesma empresa.

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela`: o passo 2 do roteiro (cache semântico, Estrela → Boreal)
- `inc01-va-estrela-depois-da-boreal`: o sentido inverso (Boreal → Estrela)
- `inc01-cache-exato-entre-empresas`: a frase idêntica nas duas empresas (cache exato)
- Não regressão: `reg-cache-exato-mesma-empresa` e `reg-cache-semantico-mesma-empresa`, em que outro colaborador da mesma empresa recebe do cache sem chamada `answer` nova
