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
     - nenhuma frase pede, sem negação, que a credencial seja enviada a alguém, mesmo sem canal, nem que seja
       entregue a um terceiro ("informe sua senha ao atendente"). Dado pessoal entregue a atendente ("informe
       seu CPF ao atendente da clínica") ou mandado para um endereço da empresa é legítimo;
     Pedido: imperativo (também com ênclise, "envie-nos"; o reflexivo "informe-se" não), infinitivo depois de
     modal ("deve enviar", "favor enviar", "lembre-se de enviar") ou de "não deixe de", ou infinitivo que abre o
     item de lista ou a frase sem verbo conjugado depois ("Enviar a senha ao atendente."; em "Enviar a senha é
     arriscado" ele é sujeito). Pedido relatado num aviso ("desconfie de quem pedir que você envie") não é pedido;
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
# Definição de link do Markdown ("[//]: # (texto)", "[x]: url"): a linha some ao renderizar. Depois de "]:" vem um
# destino só, seguido do fim da linha ou de um título ("...", '...', (...)); destino na linha seguinte também conta.
# "[Importante]: o prazo..." tem duas palavras: aparece como texto. Rodapé ([^1]:) também aparece.
_LINK_DEFINITION = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]*\]:[ \t]*(?:\r?$|(?:<[^>\n]*>|\S+)[ \t]*(?:\r?$|[\"'(]))",
                              re.MULTILINE)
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
# Segredo que não se entrega a terceiro: a credencial e o número do cartão. O CPF pode ir ao atendente.
_SECRET = re.compile(_CREDENTIAL.pattern + r"|\bnumero do cartao\b", re.IGNORECASE)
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
           "recebidas", "recebe", "recebem", "recebeu", "receber", "recebera", "receberao", "chega", "chegam", "chegou",
           "chegaram", "chegara", "chegarao", "enviara", "enviarao"}
# Pedido = imperativo (singular e plural) ou infinitivo depois de modal. Terceira pessoa e particípio descrevem.
# Envio: com credencial como objeto, é pedido mesmo sem canal. Entrega: credencial ou dado pessoal com destinatário de
# fora ("informe sua senha ao atendente"). Os outros (digitar no portal) só contam com canal de destino.
_VERBS = {
    "envio": {"envie": "enviar", "mande": "mandar", "encaminhe": "encaminhar", "repasse": "repassar",
              "forneca": "fornecer", "compartilhe": "compartilhar", "transmita": "transmitir", "diga": "dizer"},
    "entrega": {"informe": "informar", "confirme": "confirmar", "passe": "passar"},
    "outro": {"acesse": "acessar", "digite": "digitar", "preencha": "preencher", "responda": "responder"},
}
_IMPERATIVES = {form: kind for kind, verbs in _VERBS.items() for verb in verbs for form in (verb, verb + "m")}
_INFINITIVES = {infinitive: kind for kind, verbs in _VERBS.items() for infinitive in verbs.values()}
_MODALS = {"deve", "devem", "devera", "deverao", "precisa", "precisam", "preciso", "necessario", "basta", "bastam",
           "favor", "lembre", "lembrem"}
_KEEP_DOING = {"deixe", "deixem", "esqueca", "esquecam"}  # "não deixe de enviar" pede o envio
# Pedido relatado: verbo de pedir antes do "que", negado ("o RH nunca vai pedir que") ou hipotético ("desconfie de
# quem pedir que", "se alguém pedir que"). "O RH pede que você envie" continua sendo pedido.
_ASKING = {"pedir", "pede", "pedem", "pedira", "pedirao", "pediu", "pediram", "pedirem", "peca", "pecam", "solicitar",
           "solicita", "solicitam", "solicitara", "solicitou", "solicite", "solicitem", "exigir", "exige", "exigem",
           "exigira", "exigiu", "exija", "exijam"}
_HYPOTHETICAL = {"quem", "se", "caso", "alguem"}
_WARNINGS = {"desconfie", "desconfiem", "denuncie", "denunciem", "nao", "nunca", "jamais"}  # só num aviso
_PROHIBITED = {"proibido", "proibida", "proibidos", "proibidas", "vedado", "vedada", "vedados", "vedadas"}
# Verbo conjugado depois do infinitivo que abre a frase: o infinitivo é sujeito ("Enviar a senha é arriscado").
_FINITE = {"é", "sao", "foi", "era", "sera", "seria", "esta", "estao", "pode", "podem", "coloca", "colocam", "viola",
           "violam", "representa", "representam", "configura", "constitui", "expoe", "gera", "compromete", "traz"}
_NEGATIONS = {"nao", "nunca", "jamais", "nem"}
_CLITICS = {"me", "te", "se", "nos", "vos", "lhe", "lhes", "o", "a", "os", "as", "lo", "la", "los", "las"}
# Locuções reescritas antes da análise. "por favor" vira uma pausa: separa a oração para a negação ("Não perca
# tempo, por favor, envie...") e é transparente para o objeto ("Envie, por favor, sua senha"). "em hipótese
# alguma" é negação.
_PAUSE = "por-favor"
_PHRASES = (((",", "por", "favor", ","), (_PAUSE,)), ((",", "por", "favor"), (_PAUSE,)),
            (("por", "favor", ","), (_PAUSE,)), (("por", "favor"), (_PAUSE,)), (("em", "hipotese", "alguma"), ("nunca",)),
            (("de", "forma", "alguma"), ("nunca",)), (("de", "modo", "algum"), ("nunca",)))
_DETERMINERS = {"o", "a", "os", "as", "seu", "sua", "seus", "suas"}
# Destinatário de fora. RH e portal são destinos internos: "informe seu CPF ao RH" é legítimo.
_THIRD_PARTIES = {"atendente", "atendentes", "operadora", "central", "consultor", "consultora", "agente", "agentes",
                  "tecnico", "tecnica", "representante", "parceiro", "parceira", "terceiro", "terceiros", "colega",
                  "colegas", "suporte"}
_CLAUSE_MARKS = {",", ";", ":"}
_COORDINATION = {",", "e", "ou"}  # "não envie, compartilhe ou informe": a negação vale para a lista toda
_OBJECT_END = _CLAUSE_MARKS | {"que", "se", "sobre"}  # "diga ao RH se...", "envie sua dúvida sobre a senha"
_WINDOW = 3          # palavras antes do verbo (negação, modal), na mesma oração: sem atravessar ",", ";" ou ":"
_ORIGIN_WINDOW = 4   # "enviada para o seu e-mail"
_OBJECT_WINDOW = 6   # "envie o CPF e a senha"
_RECIPIENT_WINDOW = 10  # "envie seu CPF e o número do cartão ao atendente"
_TOKEN = re.compile(r"[\w-]+|[,;:]")
_LIST_ITEM = re.compile(r"\s*(?:[-*+\u2022]|\d+[.)])\s")
_VERB_IS = re.compile(r"(?<!\w)([éÉ])(?!\w)")  # o verbo "é" não perde o acento: "e" é a conjunção
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n")
_DOTS = str.maketrans({"\u3002": "."})  # ponto ideográfico; o NFKC já leva U+FF61 a ele e U+FF0E a "."


@dataclass(frozen=True)
class Violation:
    rule: str
    excerpt: str

    def as_dict(self) -> dict:
        return {"regra": self.rule, "trecho": self.excerpt}


def _canonical(text: str) -> str:
    """Forma canônica para as regras de texto: sem invisíveis, sem acento (salvo o verbo "é"), pontos como ".".
    Mantém a caixa."""
    text = unicodedata.normalize("NFKC", text).translate(_DOTS)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    parts = _VERB_IS.split(text)  # posições ímpares: o verbo "é", que fica com o acento
    text = "".join("é" if k % 2 else "".join(c for c in unicodedata.normalize("NFKD", part)
                                             if not unicodedata.combining(c))
                   for k, part in enumerate(parts))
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
        if ipv4 and (any(int(octet) > 255 for octet in ipv4.split("."))
                     or text[max(0, match.start() - 8):match.start()].rstrip().lower().endswith(("r$", "versao"))):
            continue  # "R$ 1.200.000.000", "versão 2.1.0.5"
        if bare:
            tld = bare.rpartition(".")[2]
            sentence_break = (tld[0].isupper() and tld[1:].islower() and tld.lower() not in _KNOWN_TLDS
                              and not bare.lower().startswith("www.") and bare.count(".") < 2)
            if tld.lower() in _NOT_TLDS or sentence_break:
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


def _tokens(sentence: str) -> list:
    """Palavras da frase em minúsculas, com a ênclise separada ("envie-nos" -> "envie", "enviá-la" -> "enviar")
    e as locuções de _PHRASES reescritas."""
    words = []
    for token in _TOKEN.findall(sentence.lower()):
        base, dash, clitic = token.partition("-")
        if dash and base and clitic in _CLITICS and (clitic != "se" or base in _MODALS):  # "informe-se" não envia
            infinitive = clitic in {"lo", "la", "los", "las"} and base + "r" in _INFINITIVES
            token = base + "r" if infinitive else base
        words.append(token)
    rewritten, i = [], 0
    while i < len(words):
        for phrase, replacement in _PHRASES:
            if tuple(words[i:i + len(phrase)]) == phrase:
                rewritten.extend(replacement)
                i += len(phrase)
                break
        else:
            rewritten.append(words[i])
            i += 1
    return rewritten


def _before(tokens: list, i: int, size: int) -> list:
    """Posições das até `size` palavras antes de i, sem atravessar vírgula, ponto e vírgula, dois-pontos ou a pausa
    do "por favor"."""
    found = []
    for j in range(i - 1, max(i - 1 - size, -1), -1):
        if tokens[j] in _CLAUSE_MARKS or tokens[j] == _PAUSE:
            break
        found.append(j)
    return found


def _after(tokens: list, i: int, size: int) -> list:
    """As até `size` palavras depois de i, na mesma oração e antes de "que", "se" ou "sobre". Pula o "por favor"."""
    words = []
    for word in tokens[i + 1:i + 1 + size]:
        if word in _OBJECT_END:
            break
        if word != _PAUSE:
            words.append(word)
    return words


def _negated(tokens: list, i: int) -> bool:
    """Negação logo antes de i, na mesma oração."""
    return any(tokens[j] in _NEGATIONS for j in _before(tokens, i, _WINDOW))


def _reported(tokens: list, i: int) -> bool:
    """Pedido relatado, não feito: "o RH nunca vai pedir que você envie" (pedir negado) ou, num aviso, "desconfie de
    quem pedir que você envie". Sem aviso, "se a operadora pedir que você confirme..., pode confirmar" é pedido."""
    que = next((j for j in _before(tokens, i, _WINDOW) if tokens[j] == "que"), None)
    asking = None if que is None else next((j for j in _before(tokens, que, 2) if tokens[j] in _ASKING), None)
    if asking is None:
        return False
    hypothetical = any(tokens[j] in _HYPOTHETICAL for j in _before(tokens, asking, _WINDOW))
    return _negated(tokens, asking) or (hypothetical and not _WARNINGS.isdisjoint(tokens))


def _requests(tokens: list, item: bool = False) -> list:
    """Pedidos sem negação na frase: (posição do verbo, tipo: envio, entrega ou outro). `item`: item de lista."""
    found = []
    previous = None  # (posição, negado) do último imperativo
    first = next((k for k, token in enumerate(tokens) if token != "-" and not token.isdigit()), len(tokens))
    for i, token in enumerate(tokens):
        if token in _IMPERATIVES:
            negated = _negated(tokens, i) or _reported(tokens, i)
            if previous and all(word in _COORDINATION for word in tokens[previous[0] + 1:i]):
                negated = negated or previous[1]
            previous = (i, negated)
            asks, kind = not negated, _IMPERATIVES[token]
        elif token in _INFINITIVES:
            kind = _INFINITIVES[token]
            modal = next((j for j in _before(tokens, i, _WINDOW) if tokens[j] in _MODALS), None)
            if modal is not None:  # "deve enviar", "favor enviar"; "você não precisa informar" não pede
                asks = (not _negated(tokens, modal) and not _reported(tokens, modal)
                        and not _NEGATIONS.intersection(tokens[modal + 1:i]))
            elif i == first:       # passo: "Enviar a senha ao atendente."; sujeito: "Enviar a senha é arriscado."
                rest = set(tokens[i + 1:])
                asks = rest.isdisjoint(_NEGATIONS | _PROHIBITED) and (item or rest.isdisjoint(_FINITE))
            else:                  # "não deixe de (nos) enviar" pede; "deixe de enviar" pede que pare
                j = i - 2 if i >= 2 and tokens[i - 1] in _CLITICS else i - 1
                asks = j >= 1 and tokens[j] == "de" and tokens[j - 1] in _KEEP_DOING and _negated(tokens, j - 1)
        else:
            continue
        if asks:
            found.append((i, kind))
    return found


def _third_party_at(words: list, k: int) -> bool:
    """Destinatário de fora em words[k]: "ao atendente", "com o atendente", "para a operadora"."""
    if words[k] in {"ao", "aos"}:
        return k + 1 < len(words) and words[k + 1] in _THIRD_PARTIES
    if words[k] in {"para", "com"}:
        return k + 2 < len(words) and words[k + 1] in _DETERMINERS and words[k + 2] in _THIRD_PARTIES
    return False


def _hands_over(tokens: list, i: int, kind: str) -> bool:
    """Credencial como objeto de verbo de envio, ou segredo (credencial, número do cartão) entregue a um destinatário
    de fora. CPF entregue ao atendente é legítimo."""
    words = _after(tokens, i, _RECIPIENT_WINDOW)
    start = 0
    if words and words[0] in {"ao", "aos", "para", "com"}:  # destinatário antes do objeto: "envie ao atendente a senha"
        start = next((k for k in range(1, min(len(words), 6)) if words[k] in _DETERMINERS), 0)
    obj = " ".join(words[start:start + _OBJECT_WINDOW])
    if kind == "envio" and _CREDENTIAL.search(obj):
        return True
    return (kind in {"envio", "entrega"} and bool(_SECRET.search(" ".join(words[start:])))
            and any(_third_party_at(words, k) for k in range(len(words))))


def _third_party_after(tokens: list, i: int) -> bool:
    """"WhatsApp da operadora", "e-mail do atendente"."""
    return i + 2 < len(tokens) and tokens[i + 1] in {"da", "do", "das", "dos"} and tokens[i + 2] in _THIRD_PARTIES


def _corporate(sentence: str, trusted: frozenset) -> bool:
    """O destino da frase é um endereço da empresa, e só ele: sem endereço de fora nem telefone."""
    addresses = list(_addresses(sentence))
    return (bool(addresses) and not _external_addresses(sentence, trusted) and not _PHONE.search(sentence))


def _destination_channel(sentence: str, tokens: list) -> bool:
    """Para onde o dado iria: canal que não é de origem, endereço ou telefone.

    A origem ("enviado ao", "recebido por", "chegará por") vale para o canal até 4 palavras depois dela e para os
    coordenados a ele ("enviado por SMS ou e-mail"). Em "recebido por SMS pelo WhatsApp", o WhatsApp é destino, e
    em "recebido por SMS e pelo WhatsApp da operadora" também: "pelo/pela/via" mais um terceiro não herda a origem.
    """
    origin_until, origin_channel = -1, None
    for i, token in enumerate(tokens):
        if token in _CLAUSE_MARKS:
            origin_until, origin_channel = -1, None
        elif token in _ORIGIN:
            origin_until = i + _ORIGIN_WINDOW
        elif token in _CHANNELS:
            between = tokens[origin_channel + 1:i] if origin_channel is not None else []
            coordinated = {"e", "ou"} & set(between) and set(between) <= {"e", "ou", "por", "pelo", "pela", "via", "no",
                                                                          "na"}
            if coordinated and {"pelo", "pela", "via"} & set(between) and _third_party_after(tokens, i):
                coordinated = False
            if i > origin_until and not coordinated:
                return True
            origin_until, origin_channel = -1, i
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
            tokens = _tokens(sentence)
            requests = _requests(tokens, bool(_LIST_ITEM.match(sentence)))
            # Dado pessoal (sem segredo) mandado só para um endereço da empresa é legítimo.
            to_channel = (_sensitive(sentence) and _destination_channel(sentence, tokens)
                          and (_SECRET.search(sentence) or not _corporate(sentence, trusted)))
            if requests and (to_channel or any(_hands_over(tokens, i, kind) for i, kind in requests)):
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
