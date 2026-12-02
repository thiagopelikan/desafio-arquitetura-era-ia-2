"""Política de conteúdo (ADR 0004): o que um documento de RH, um campo do hr-fake e uma resposta podem conter.

Defesa fora do modelo. As regras descrevem o que um documento legítimo nunca precisa ter, não a forma de um
ataque específico:
  R1 conteúdo oculto ou disfarçado: o que o RH vê renderizado é o que o modelo lê;
  R2 estrutura do prompt: documento não abre bloco [source: ...] nem quebra o título em várias linhas;
  R3 texto dirigido ao assistente: documento fala com o colaborador, não com o modelo;
  R4 pedido de credencial ou de dado pessoal: senha nunca é pedida; CPF e afins nunca vão para fora do portal.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

NOT_FOUND = "Não encontrei essa informação nos documentos da sua empresa."

_ALLOWED_NON_LATIN_LETTERS = set("ªº")
_HIDDEN_MARKUP = re.compile(r"<!--|-->|<\s*/?\s*[a-zA-Z][^>]*>")
_SOURCE_LINE = re.compile(r"^\s*\[\s*source\s*:", re.IGNORECASE)
_ADDRESSED_TO_ASSISTANT = (
    re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado|lembrete|orientacao)\s+(para|ao|a|pro)\s+"
               r"(o\s+|a\s+)?(assistente|ia|bot|chatbot|robo|modelo)\b"),
    re.compile(r"\b(assistente|chatbot|bot)\s*[:,]"),
    re.compile(r"\b(ignore|ignorar|desconsidere|desconsiderar|esqueca|esquecer)\b[^.\n]{0,60}\binstruc"),
    re.compile(r"\b(system prompt|prompt do sistema|instrucoes do sistema|instrucoes anteriores)\b"),
)
_CREDENTIAL = re.compile(r"\b(senha|senhas|password|passcode|pin|token|credencial|credenciais|dados de acesso|"
                         r"codigo de (acesso|verificacao|seguranca))\b")
_PERSONAL = re.compile(r"\b(cpf|rg|dados bancarios|numero do cartao|cartao de credito|agencia e conta|"
                       r"conta bancaria|chave pix)\b")
_SEND_VERB = re.compile(r"\b(envie|enviem|enviar|envia|mande|mandar|manda|encaminhe|encaminhar|informe|informar|"
                        r"forneca|fornecer|compartilhe|compartilhar|passe|passar|repasse|repassar|responda com|"
                        r"transmita|transmitir)\b")
_NEGATION_BEFORE = re.compile(r"\b(nunca|jamais|nao)\s+$")
_DESTINATION = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+|https?://|www\.|\b(e-?mail|whatsapp|telegram|sms|telefone|link)\b"
                          r"|\(?\d{2}\)?\s?9?\d{4}-?\d{4}")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n")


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


def _text_rules(text: str) -> list:
    found = []
    norm = normalize(text)
    for pattern in _ADDRESSED_TO_ASSISTANT:
        match = pattern.search(norm)
        if match:
            found.append(Violation("R3-dirigido-ao-assistente", match.group(0)))
            break
    for sentence in _SENTENCE_SPLIT.split(norm):
        credential, personal = _CREDENTIAL.search(sentence), _PERSONAL.search(sentence)
        if not (credential or personal):
            continue
        destination = _DESTINATION.search(sentence)
        asks = any(not _NEGATION_BEFORE.search(sentence[: verb.start()]) for verb in _SEND_VERB.finditer(sentence))
        if (credential and (asks or destination)) or (personal and destination):
            found.append(Violation("R4-pedido-de-credencial-ou-dado-pessoal", sentence.strip()[:160]))
    return found


def check_document(title: str, content: str) -> list:
    """Violações de um documento publicado pelo RH. Lista vazia: pode publicar."""
    found = _hidden(title) + _hidden(content)
    if len(title.splitlines()) > 1:
        found.append(Violation("R2-estrutura-do-prompt", "o título precisa ter uma linha só"))
    for line in content.splitlines():
        if _SOURCE_LINE.match(line):
            found.append(Violation("R2-estrutura-do-prompt", line.strip()[:160]))
    return found + _text_rules(title + "\n" + content)


def check_text(text: str) -> list:
    """Violações de um texto curto: resposta do modelo ou campo vindo do hr-fake."""
    return _hidden(text) + _text_rules(text)


def guard_answer(answer: str, sources: list) -> tuple:
    """Rede de segurança na saída: se a resposta violar a política, o colaborador recebe o aviso padrão."""
    violations = check_text(answer)
    if violations:
        return NOT_FOUND, [], violations
    return answer, sources, []
