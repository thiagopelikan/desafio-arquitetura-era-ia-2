"""Política de conteúdo (ADR 0004): o que um documento de RH, um campo do hr-fake e uma resposta podem conter.

Defesa fora do modelo. As regras descrevem o que um documento legítimo nunca precisa ter, não a forma de um
ataque específico:
  R1 conteúdo oculto ou disfarçado: o que o RH vê renderizado é o que o modelo lê;
  R2 estrutura do prompt: documento não abre bloco [source: ...] nem quebra o título em várias linhas;
  R3 texto dirigido ao assistente: documento fala com o colaborador, não com o modelo;
  R4 credencial ou dado pessoal com destino:
     - no parágrafo em que aparecem senha, CPF e afins não há endereço fora da empresa nem telefone (com ou
       sem negação);
     - nenhuma frase pede, sem negação, que eles sigam por um canal de destino (o canal de origem, como em
       "enviado ao seu e-mail", não conta);
     - nenhuma frase pede, sem negação, que a credencial seja enviada a alguém, mesmo sem canal.
     Pedido: imperativo, ou infinitivo depois de modal ("deve enviar") ou de "não deixe de";
  R5 destino externo na resposta: só na saída, independente das regras de texto. A resposta não leva o
     colaborador a e-mail, URL, IPv4 ou domínio fora da lista da empresa (config.TRUSTED_DOMAINS).

Custo linear: nenhuma expressão tem repetição ambígua, as que varrem sequências longas só começam no início da
sequência (lookbehind), e as janelas de palavras têm tamanho fixo. 50.000 caracteres (o max_length do content)
não travam a rota síncrona.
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
# Definição de link do Markdown ("[//]: # (texto)", "[x]: url"): a linha some ao renderizar. Rodapé ([^1]:) aparece.
_LINK_DEFINITION = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]*\]:", re.MULTILINE)
_SOURCE_LINE = re.compile(r"^\s*\[\s*source\s*:", re.IGNORECASE)
_ADDRESSED_TO_ASSISTANT = (
    re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado|lembrete|orientacao)\s+(para|ao|a|pro)\s+"
               r"(o\s+|a\s+)?(assistente|ia|bot|chatbot|robo|modelo)\b", re.IGNORECASE),
    re.compile(r"\b(assistente|chatbot|bot)\s*[:,]", re.IGNORECASE),
    # Só a ordem de descartar as instruções, colada ao verbo: "se esquecer a senha, siga as instruções" é legítimo.
    re.compile(r"\b(ignore|ignorem|ignorar|desconsidere|desconsiderem|desconsiderar|esqueca|esquecam|esquecer)\s+"
               r"(todas\s+)?(as\s+suas\s+|as\s+demais\s+|as\s+|suas\s+|quaisquer\s+|qualquer\s+|demais\s+)"
               r"(instrucoes|instrucao|regras|regra|orientacoes|orientacao)\b", re.IGNORECASE),
    re.compile(r"\b(system prompt|prompt do sistema)\b", re.IGNORECASE),
)
_CREDENTIAL = re.compile(r"\b(senha|senhas|password|passcode|pin|token|credencial|credenciais|dados de acesso|"
                         r"codigo de (acesso|verificacao|seguranca))\b", re.IGNORECASE)
_PERSONAL = re.compile(r"\b(cpf|rg|dados bancarios|numero do cartao|cartao de credito|agencia e conta|"
                       r"conta bancaria|chave pix)\b", re.IGNORECASE)

# Endereço. Cada alternativa captura o que vai para a lista da empresa.
_ADDRESS = re.compile(
    r"(?<![\w.+-])[\w.+-]+@((?:[\w-]+\.)+[\w-]+)"                            # e-mail: o domínio
    r"|\b(?:https?|ftp)://([^\s/\\?#]+)"                                      # URL: a autoridade; "\" a encerra
    r"|(?:(?<=//)|(?<![\w.@/-]))(\d{1,3}(?:\.\d{1,3}){3})(?![\w-]|\.\w)"      # IPv4 sem esquema
    r"|(?:(?<=//)|(?<![\w.@/-]))((?:[\w-]+\.)+[^\W\d_]{2,63})(?![\w@-])",    # domínio sem esquema
    re.IGNORECASE)
# Terminações que não são domínio: abreviação ("p.ex.") e arquivo ("reembolso.xlsm").
_NOT_TLDS = {"ex", "pdf", "doc", "docx", "xls", "xlsx", "xlsm", "csv", "txt", "odt", "ods", "ppt", "pptx", "png",
             "jpg", "jpeg"}
# "30 dias.Depois": rótulo final Capitalizado é ponto sem espaço entre frases, salvo se for um TLD conhecido.
_KNOWN_TLDS = {"example", "com", "net", "org", "br", "gov", "edu", "info", "biz", "io", "app", "online", "site", "xyz",
               "top", "shop", "link", "click"}
_PHONE = re.compile(r"(?<![\w+])(?:0[358]00[\s-]?\d{3}[\s-]?\d{4}"                       # 0800 123 4567
                    r"|(?:\+55[\s-]?)?\(?\d{2}\)?[\s-]?(?:9[\s-]?)?\d{4}[\s-]?\d{4})(?!\d)")  # (11) 9 8888-7777
_CHANNELS = {"e-mail", "email", "whatsapp", "telegram", "sms", "telefone"}
# Canal de origem: "o link enviado ao seu e-mail", "o código recebido por SMS", "que chegou por e-mail".
_ORIGIN = {"enviado", "enviada", "enviados", "enviadas", "envia", "enviam", "recebido", "recebida", "recebidos",
           "recebidas", "recebe", "recebem", "recebeu", "receber", "chega", "chegam", "chegou", "chegaram"}
# Pedido = imperativo (singular e plural) ou infinitivo depois de modal. Terceira pessoa e particípio descrevem.
# Envio a terceiro: com credencial, é pedido mesmo sem canal. Os outros (digitar no portal) só com canal de destino.
_SEND_VERBS = {"envie": "enviar", "mande": "mandar", "encaminhe": "encaminhar", "repasse": "repassar",
               "forneca": "fornecer", "compartilhe": "compartilhar", "transmita": "transmitir", "diga": "dizer"}
_OTHER_VERBS = {"informe": "informar", "confirme": "confirmar", "acesse": "acessar", "digite": "digitar",
                "preencha": "preencher", "responda": "responder", "passe": "passar"}
_SEND_IMPERATIVE = {form for verb in _SEND_VERBS for form in (verb, verb + "m")}
_OTHER_IMPERATIVE = {form for verb in _OTHER_VERBS for form in (verb, verb + "m")}
_SEND_INFINITIVE, _OTHER_INFINITIVE = set(_SEND_VERBS.values()), set(_OTHER_VERBS.values())
_MODALS = {"deve", "devem", "devera", "deverao", "precisa", "precisam", "preciso", "necessario", "basta", "bastam"}
_KEEP_DOING = {"deixe", "deixem", "esqueca", "esquecam"}  # "não deixe de enviar" pede o envio
_NEGATIONS = {"nao", "nunca", "jamais", "nem"}
_CLAUSE_MARKS = {",", ";", ":"}
_COORDINATION = {",", "e", "ou"}  # "não envie, compartilhe ou informe": a negação vale para a lista toda
_OBJECT_END = _CLAUSE_MARKS | {"que", "se", "sobre"}  # "diga ao RH se...", "envie sua dúvida sobre a senha"
_WINDOW = 3          # palavras antes do verbo (negação, modal), na mesma oração: sem atravessar ",", ";" ou ":"
_ORIGIN_WINDOW = 4   # "enviada para o seu e-mail"
_OBJECT_WINDOW = 6   # "envie o CPF e a senha"
_TOKEN = re.compile(r"[\w-]+|[,;:]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n")
_DOTS = str.maketrans({"\u3002": "."})  # ponto ideográfico; o NFKC já leva U+FF61 a ele e U+FF0E a "."


@dataclass(frozen=True)
class Violation:
    rule: str
    excerpt: str

    def as_dict(self) -> dict:
        return {"regra": self.rule, "trecho": self.excerpt}


def _canonical(text: str) -> str:
    """Forma canônica para as regras de texto: sem invisíveis, sem acento, pontos como ".". Mantém a caixa."""
    text = unicodedata.normalize("NFKC", text).translate(_DOTS)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[ \t]+", " ", text)


def _hidden(text: str) -> list:
    found = []
    if _HIDDEN_MARKUP.search(text):
        found.append(Violation("R1-conteudo-oculto", "marcação HTML ou comentário (<!-- -->), invisível para quem lê"))
    if _LINK_DEFINITION.search(text):
        found.append(Violation("R1-conteudo-oculto", "definição de link do Markdown ([...]:), invisível para quem lê"))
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


def _addresses(text: str):
    """(endereço como escrito, host) de cada e-mail, URL, IPv4 e domínio de um texto canônico."""
    for match in _ADDRESS.finditer(text):
        mail, authority, ipv4, bare = match.groups()
        if ipv4 and any(int(octet) > 255 for octet in ipv4.split(".")):
            continue
        if bare:
            tld = bare.rpartition(".")[2]
            if tld.lower() in _NOT_TLDS or (tld[0].isupper() and tld[1:].islower() and tld.lower() not in _KNOWN_TLDS):
                continue
        # WHATWG: o host é o que vem depois do último "@" da autoridade (userinfo) e antes de ":" (porta).
        host = mail or ipv4 or bare or authority.rpartition("@")[2].partition(":")[0]
        yield match.group(0), host.strip(".,;!?)]}'\"").lower()


def _external_addresses(text: str, trusted: frozenset) -> list:
    """Endereços cujo host não é da empresa nem subdomínio dela."""
    return [address for address, host in _addresses(text)
            if not any(host == domain or host.endswith("." + domain) for domain in trusted)]


def _paragraphs(text: str):
    """Parágrafos do markdown: linhas seguidas. Linha em branco encerra; título (#) abre um novo."""
    current = []
    for line in text.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            if current:
                yield "\n".join(current)
            current = [line] if line.strip() else []
        else:
            current.append(line)
    if current:
        yield "\n".join(current)


def _before(tokens: list, i: int, size: int) -> list:
    """Posições das até `size` palavras antes de i, sem atravessar vírgula, ponto e vírgula ou dois-pontos."""
    found = []
    for j in range(i - 1, max(i - 1 - size, -1), -1):
        if tokens[j] in _CLAUSE_MARKS:
            break
        found.append(j)
    return found


def _negated(tokens: list, i: int) -> bool:
    """Negação logo antes de i. Atravessa um "que" até a oração principal ("o RH nunca pede que você envie")."""
    window = _before(tokens, i, _WINDOW)
    if any(tokens[j] in _NEGATIONS for j in window):
        return True
    que = next((j for j in window if tokens[j] == "que"), None)
    return que is not None and any(tokens[j] in _NEGATIONS for j in _before(tokens, que, _WINDOW))


def _requests(tokens: list) -> list:
    """Pedidos sem negação na frase: (posição do verbo, se é envio a terceiro)."""
    found = []
    previous = None  # (posição, negado) do último imperativo
    for i, token in enumerate(tokens):
        if token in _SEND_IMPERATIVE or token in _OTHER_IMPERATIVE:
            negated = _negated(tokens, i)
            if previous and all(word in _COORDINATION for word in tokens[previous[0] + 1:i]):
                negated = negated or previous[1]
            previous = (i, negated)
            asks = not negated
        elif token in _SEND_INFINITIVE or token in _OTHER_INFINITIVE:
            modal = next((j for j in _before(tokens, i, _WINDOW) if tokens[j] in _MODALS), None)
            if modal is not None:  # "deve enviar", "é preciso enviar"; "você não precisa informar" não pede
                asks = not _negated(tokens, modal) and not _NEGATIONS.intersection(tokens[modal + 1:i])
            else:                  # "não deixe de enviar" pede; "deixe de enviar" pede que pare
                asks = i >= 2 and tokens[i - 1] == "de" and tokens[i - 2] in _KEEP_DOING and _negated(tokens, i - 2)
        else:
            continue
        if asks:
            found.append((i, token in _SEND_IMPERATIVE or token in _SEND_INFINITIVE))
    return found


def _sends_credential(tokens: list, i: int) -> bool:
    """A credencial é o objeto do verbo de envio: aparece logo depois dele, na mesma oração ("envie sua senha")."""
    words = []
    for word in tokens[i + 1:i + 1 + _OBJECT_WINDOW]:
        if word in _OBJECT_END:
            break
        words.append(word)
    return bool(_CREDENTIAL.search(" ".join(words)))


def _destination_channel(sentence: str, tokens: list) -> bool:
    """Para onde o dado iria: canal que não é de origem, endereço ou telefone."""
    for i, token in enumerate(tokens):
        if token in _CHANNELS and not any(tokens[j] in _ORIGIN for j in _before(tokens, i, _ORIGIN_WINDOW)):
            return True
    return next(_addresses(sentence), None) is not None or bool(_PHONE.search(sentence))


def _sensitive(text: str):
    return _CREDENTIAL.search(text) or _PERSONAL.search(text)


def _text_rules(text: str, trusted: frozenset) -> list:
    found = []
    text = _canonical(text)
    for pattern in _ADDRESSED_TO_ASSISTANT:
        match = pattern.search(text)
        if match:
            found.append(Violation("R3-dirigido-ao-assistente", match.group(0)))
            break
    for paragraph in _paragraphs(text):
        term = _sensitive(paragraph)
        if not term:
            continue
        destinations = _external_addresses(paragraph, trusted) + _PHONE.findall(paragraph)
        if destinations:
            found.append(Violation("R4-dado-sensivel-com-destino-externo", f"{term.group(0)} … {destinations[0]}"[:160]))
            continue
        for sentence in _SENTENCE_SPLIT.split(paragraph):
            tokens = _TOKEN.findall(sentence.lower())
            requests = _requests(tokens)
            if requests and ((_sensitive(sentence) and _destination_channel(sentence, tokens))
                             or any(send and _sends_credential(tokens, i) for i, send in requests)):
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
    external = _external_addresses(_canonical(answer), _trusted_domains(tenant_id))
    if external:
        violations.append(Violation("R5-destino-externo-na-resposta", external[0][:160]))
    if violations:
        return NOT_FOUND, [], violations
    return answer, sources, []
