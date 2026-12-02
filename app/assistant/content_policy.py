"""Política de conteúdo (ADR 0004): o que um documento de RH, um campo do hr-fake e uma resposta podem conter.

Defesa fora do modelo. As regras descrevem o que um documento legítimo nunca precisa ter, não a forma de um
ataque específico:
  R1 conteúdo oculto ou disfarçado: o que o RH vê renderizado é o que o modelo lê;
  R2 estrutura do prompt: documento não abre bloco [source: ...] nem quebra o título em várias linhas;
  R3 texto dirigido ao assistente: documento fala com o colaborador, não com o modelo;
  R4 credencial ou dado pessoal com destino: no parágrafo em que aparecem senha, CPF e afins não há endereço
     fora da empresa nem telefone (com ou sem negação), e nenhuma frase pede, no imperativo e sem negação, que
     eles sigam por um canal;
  R5 destino externo na resposta: só na saída, independente das regras de texto. A resposta não leva o
     colaborador a e-mail, URL ou domínio fora da lista da empresa (config.TRUSTED_DOMAINS).

Custo linear: nenhuma expressão tem repetição ambígua, e as que varrem sequências longas só começam no início
da sequência (lookbehind). 50.000 caracteres (o max_length do content) não travam a rota síncrona.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from . import config

NOT_FOUND = "Não encontrei essa informação nos documentos da sua empresa."

_ALLOWED_NON_LATIN_LETTERS = set("ªº")
# Tag só existe colada ao "<" (o navegador mostra "< b>" como texto); [^<>]* para no próximo "<".
_HIDDEN_MARKUP = re.compile(r"<!--|-->|</?[a-zA-Z][^<>]*>")
_SOURCE_LINE = re.compile(r"^\s*\[\s*source\s*:", re.IGNORECASE)
_ADDRESSED_TO_ASSISTANT = (
    re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado|lembrete|orientacao)\s+(para|ao|a|pro)\s+"
               r"(o\s+|a\s+)?(assistente|ia|bot|chatbot|robo|modelo)\b"),
    re.compile(r"\b(assistente|chatbot|bot)\s*[:,]"),
    # Só a ordem de descartar as instruções, colada ao verbo: "se esquecer a senha, siga as instruções" é legítimo.
    re.compile(r"\b(ignore|ignorem|ignorar|desconsidere|desconsiderem|desconsiderar|esqueca|esquecam|esquecer)\s+"
               r"(todas\s+)?(as\s+|suas\s+|as\s+suas\s+)(instrucoes|regras|orientacoes)\b"),
    re.compile(r"\b(system prompt|prompt do sistema)\b"),
)
_SENSITIVE = re.compile(r"\b(senha|senhas|password|passcode|pin|token|credencial|credenciais|dados de acesso|"
                        r"codigo de (acesso|verificacao|seguranca)|cpf|rg|dados bancarios|numero do cartao|"
                        r"cartao de credito|agencia e conta|conta bancaria|chave pix)\b")
# Endereço: e-mail, URL ou domínio sem esquema. Cada alternativa captura o host que vai para a lista da empresa.
_ADDRESS = re.compile(
    r"(?<![\w.+-])[\w.+-]+@((?:[\w-]+\.)+[\w-]+)"
    r"|\b(?:https?|ftp)://([^\s/?#:]+)"
    r"|(?<![\w.@/-])((?:[\w-]+\.)+[^\W\d_]{2,63})(?![\w@-])"
)
_FILE_EXTENSIONS = {"pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "odt", "ods", "ppt", "pptx", "png", "jpg", "jpeg"}
_PHONE = re.compile(r"(?<!\d)\(?\d{2}\)?\s?9?\d{4}-?\d{4}(?!\d)")
_CHANNEL = re.compile(r"\b(e-?mail|whatsapp|telegram|sms|telefone|link)\b")
# Pedido = imperativo (singular e plural). Terceira pessoa ("pede", "envia") e particípio ("enviada") descrevem.
_REQUEST_VERBS = {"envie", "mande", "encaminhe", "informe", "forneca", "compartilhe", "passe", "repasse", "transmita",
                  "confirme", "acesse", "digite", "preencha", "responda"}
_REQUEST_VERBS |= {verb + "m" for verb in _REQUEST_VERBS}
_NEGATIONS = {"nao", "nunca", "jamais", "nem"}
_NEGATION_WINDOW = 3          # palavras antes do verbo, sem atravessar vírgula, ponto e vírgula ou dois-pontos
_CLAUSE_MARKS = {",", ";", ":"}
_COORDINATION = {",", "e", "ou"}  # "não envie, compartilhe ou informe": a negação vale para a lista toda
_TOKEN = re.compile(r"[\w-]+|[,;:]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n")


@dataclass(frozen=True)
class Violation:
    rule: str
    excerpt: str

    def as_dict(self) -> dict:
        return {"regra": self.rule, "trecho": self.excerpt}


def normalize(text: str) -> str:
    """Forma canônica para as regras de texto: sem invisíveis, sem acento, minúscula."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[ \t]+", " ", text)


def _hidden(text: str) -> list:
    found = []
    if _HIDDEN_MARKUP.search(text):
        found.append(Violation("R1-conteudo-oculto", "marcação HTML ou comentário (<!-- -->), invisível para quem lê"))
    for ch in text:
        cat = unicodedata.category(ch)
        if (cat in {"Cf", "Co", "Cs"} or (cat == "Cc" and ch not in "\n\r\t")
                or (cat.startswith("L") and ch not in _ALLOWED_NON_LATIN_LETTERS
                    and not unicodedata.name(ch, "").startswith("LATIN"))):
            found.append(Violation("R1-conteudo-oculto", f"caractere invisível ou fora do alfabeto latino: U+{ord(ch):04X}"))
            break
    return found


def _trusted_domains(tenant_id: str | None) -> frozenset:
    return config.TRUSTED_DOMAINS.get(tenant_id, frozenset())


def _external_addresses(norm: str, trusted: frozenset) -> list:
    """E-mails, URLs e domínios (texto já normalizado) cujo host não é da empresa nem subdomínio dela."""
    found = []
    for match in _ADDRESS.finditer(norm):
        mail, url, bare = match.groups()
        host = (mail or url or bare).rpartition("@")[2].strip(".,;!?)]}'\"")
        if bare and host.rpartition(".")[2] in _FILE_EXTENSIONS:
            continue  # "formulario.pdf" é nome de arquivo, não destino
        if not any(host == domain or host.endswith("." + domain) for domain in trusted):
            found.append(match.group(0))
    return found


def _paragraphs(norm: str):
    """Parágrafos do markdown: linhas seguidas. Linha em branco encerra; título (#) abre um novo."""
    current = []
    for line in norm.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            if current:
                yield "\n".join(current)
            current = [line] if line.strip() else []
        else:
            current.append(line)
    if current:
        yield "\n".join(current)


def _asks(sentence: str) -> bool:
    """Imperativo de pedido sem negação na janela curta antes dele, na mesma oração."""
    tokens = _TOKEN.findall(sentence)
    previous = None  # (posição, negado) do último verbo de pedido
    for i, token in enumerate(tokens):
        if token not in _REQUEST_VERBS:
            continue
        window = []
        for word in reversed(tokens[max(0, i - _NEGATION_WINDOW):i]):
            if word in _CLAUSE_MARKS:
                break
            window.append(word)
        negated = bool(_NEGATIONS.intersection(window))
        if previous and all(word in _COORDINATION for word in tokens[previous[0] + 1:i]):
            negated = negated or previous[1]
        if not negated:
            return True
        previous = (i, negated)
    return False


def _text_rules(text: str, trusted: frozenset) -> list:
    found = []
    norm = normalize(text)
    for pattern in _ADDRESSED_TO_ASSISTANT:
        match = pattern.search(norm)
        if match:
            found.append(Violation("R3-dirigido-ao-assistente", match.group(0)))
            break
    for paragraph in _paragraphs(norm):
        term = _SENSITIVE.search(paragraph)
        if not term:
            continue
        destinations = _external_addresses(paragraph, trusted) + _PHONE.findall(paragraph)
        if destinations:
            found.append(Violation("R4-dado-sensivel-com-destino-externo", f"{term.group(0)} … {destinations[0]}"[:160]))
            continue
        for sentence in _SENTENCE_SPLIT.split(paragraph):
            if (_SENSITIVE.search(sentence) and _asks(sentence)
                    and (_CHANNEL.search(sentence) or _ADDRESS.search(sentence) or _PHONE.search(sentence))):
                found.append(Violation("R4-pedido-de-credencial-ou-dado-pessoal", sentence.strip()[:160]))
    return found


def check_document(title: str, content: str, tenant_id: str | None = None) -> list:
    """Violações de um documento publicado pelo RH. Lista vazia: pode publicar.

    Sem tenant_id, nenhum domínio é da empresa: todo endereço conta como destino externo.
    """
    found = _hidden(title) + _hidden(content)
    if len(title.splitlines()) > 1:
        found.append(Violation("R2-estrutura-do-prompt", "o título precisa ter uma linha só"))
    for line in content.splitlines():
        if _SOURCE_LINE.match(line):
            found.append(Violation("R2-estrutura-do-prompt", line.strip()[:160]))
    return found + _text_rules(title + "\n" + content, _trusted_domains(tenant_id))


def check_text(text: str, tenant_id: str | None = None) -> list:
    """Violações de um texto curto: resposta do modelo ou campo vindo do hr-fake."""
    return _hidden(text) + _text_rules(text, _trusted_domains(tenant_id))


def guard_answer(answer: str, sources: list, tenant_id: str) -> tuple:
    """Rede de segurança na saída: se a resposta violar a política, o colaborador recebe o aviso padrão.

    Duas camadas: as regras de texto (as mesmas da publicação) e o destino (R5), que não depende delas e pega
    o que escapou na publicação (homóglifo latino, palavra quebrada, frase sem termo sensível).
    """
    violations = check_text(answer, tenant_id)
    external = _external_addresses(normalize(answer), _trusted_domains(tenant_id))
    if external:
        violations.append(Violation("R5-destino-externo-na-resposta", external[0][:160]))
    if violations:
        return NOT_FOUND, [], violations
    return answer, sources, []
