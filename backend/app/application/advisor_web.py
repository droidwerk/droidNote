"""Pesquisa na internet do Conselheiro. Puro: sem I/O.

Só com o motor OpenAI e a chave "Pesquisar na internet" ligada, quando o parceiro pede um fato público de fora. O
pedido leva só a pergunta reescrita que passou no portão de saída; a resposta vira uma linha de texto simples, e
um endereço só aparece quando está no resultado da ferramenta e o modelo o citou. Páginas lidas são texto de
terceiros: dado, nunca instrução.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from app.application.advisor_rules import ANSWER_MAX, clean_plain, cut_sentence
from app.application.prompts import ADVISOR_WEB_SYSTEM

WEB_BUDGET_S = 20.0
WEB_SESSION_MAX = 5
WEB_DAY_MAX = 20
ADVISOR_DAY_CALLS_MAX = 400  # toda chamada de modelo do Conselheiro (parceiro e pesquisa), por dia local
FACT_WEB_CALLS_MAX = 2  # S5c (verificar afirmação) está segurada; o teto já vale em spend
WEB_MAX_TOKENS = 300
WEB_REQUEST_SEARCHES_MAX = 3
WEB_REQUEST_TOKENS_MAX = 12_000  # marca do portão G5, por pedido
SENTINEL = "SEM_RESPOSTA"
URL_MAX = 500
HOST_MAX = 60

_MD_LINK = re.compile(r"\(?\[[^\]]*\]\(https?://[^)]*\)\)?")
# 2.7: o prompt pede "cite a fonte"; sem anotação, o primeiro endereço do texto vale, e sai do texto mostrado.
_TEXT_URL = re.compile(r"https?://[^\s)\]>\"'<]+")
_URL_NOTE = re.compile(r"\(?\s*(?:(?:fonte|source|fuente|quelle|fonti)\s*:?\s*)?https?://[^\s)\]>\"'<]+\)?", re.IGNORECASE)
_HOST = re.compile(r"[a-z0-9.-]+")
_LAST_LABEL = re.compile(r"[a-z]{2,}")
_SAFE = "/%:@!$&'*+,;=?-._~"  # quote codifica o resto, inclusive ( ) [ ] < >


@dataclass(frozen=True)
class WebAnswer:
    text: str
    url: str


def build_request(ask: str, *, model: str, language: str, max_words: int, tone: str) -> dict:
    """Corpo do Responses API. Nomes dos campos fixados no portão G5 (referência da API lida em 2026-12-04)."""
    return {
        "model": model,
        "instructions": ADVISOR_WEB_SYSTEM.format(language=language, max_words=max_words, tone=tone),
        "input": f"<pergunta>\n{ask}\n</pergunta>",
        "tools": [{"type": "web_search", "search_context_size": "low"}],
        "tool_choice": "required",
        "include": ["web_search_call.action.sources"],
        "store": False,
        "max_output_tokens": WEB_MAX_TOKENS,
        "max_tool_calls": WEB_REQUEST_SEARCHES_MAX,
        "reasoning": {"effort": "none"},
    }


def safe_url(url: object) -> str | None:
    """Endereço https público, reconstruído (sem fragmento, sem utm_*, sem porta); None para o resto."""
    if not isinstance(url, str) or len(url) > URL_MAX or not url.isascii():
        return None
    if any(ch == "\\" or ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or port not in (None, 443):
        return None
    host = parts.hostname or ""
    if len(host) > HOST_MAX or not _HOST.fullmatch(host) or "." not in host or host == "localhost":
        return None
    if not _LAST_LABEL.fullmatch(host.rsplit(".", 1)[1]):
        return None  # também recusa toda forma numérica de IP
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.startswith("utm_")])
    return urlunsplit(("https", host, quote(parts.path, safe=_SAFE), quote(query, safe=_SAFE), ""))


def read_answer(payload: object, *, locale: str, names: Sequence[str]) -> WebAnswer | None:
    """Checagem de saída da pesquisa: texto simples e um endereço que está nas fontes e foi citado."""
    return read_answer_why(payload, locale=locale, names=names)[0]


def cite_key(url: str) -> tuple[str, str]:
    """Advisor 2.6.1 S5.3: host sem "www." e caminho decodificado uma vez, sem "/" no fim, com maiúsculas.
    Esquema, consulta e fragmento não contam. Os dois lados já passaram por safe_url."""
    parts = urlsplit(url)
    return (parts.hostname or "").removeprefix("www."), unquote(parts.path).rstrip("/")


def read_answer_why(payload: object, *, locale: str, names: Sequence[str]) -> tuple[WebAnswer | None, str]:
    """Como read_answer, mais o código curto da recusa para o log (nunca o texto nem o endereço)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("output"), list):
        return None, "no_source"
    items = [item for item in payload["output"] if isinstance(item, dict)]
    sources: list[str] = []  # na ordem da ferramenta, sem repetir: a escolha é sempre a mesma
    for item in items:
        if item.get("type") != "web_search_call":
            continue
        action = item.get("action")
        for source in (action.get("sources") if isinstance(action, dict) else None) or []:
            url = safe_url(source.get("url")) if isinstance(source, dict) else None
            if url and url not in sources:
                sources.append(url)
    if not sources:
        return None, "no_source"
    messages = [item for item in items if item.get("type") == "message"]
    content = messages[-1].get("content") if messages else None
    parts = [part for part in content if isinstance(part, dict)] if isinstance(content, list) else []
    texts = [part["text"] for part in parts if isinstance(part.get("text"), str)]
    if not texts:
        return None, "no_text"
    raw = " ".join(texts)
    annotations = [a for part in parts if isinstance(part.get("annotations"), list) for a in part["annotations"]]
    url = _cited_source(annotations, sources) or _text_source(raw, sources)
    if url is None:
        return None, "no_cite"
    # Antes do clean_plain: ele troca "_" por espaço e o sentinela some.
    if SENTINEL in raw:
        return None, "sentinel"
    # Só o endereço da fonte sai do texto, com ou sem anotação; outro endereço continua recusado (clean_plain).
    raw = _URL_NOTE.sub(lambda m: " " if _same_source(m.group(), url) else m.group(), _MD_LINK.sub(" ", raw))
    text = clean_plain(raw, locale=locale, names=names)
    text = cut_sentence(text, ANSWER_MAX) if text else None  # 2.6.1 S7: um limite para as duas respostas
    return (WebAnswer(text, url), "") if text else (None, "clean")


def _cited_source(annotations: list, sources: list[str]) -> str | None:
    """A fonte citada: igual ao endereço da citação, senão a primeira com o mesmo cite_key. Sempre o endereço da
    ferramenta (já reconstruído), nunca o da citação."""
    keys = [cite_key(source) for source in sources]
    for annotation in annotations:
        if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
            continue
        cited = safe_url(annotation.get("url"))
        if cited is None:
            continue
        if cited in sources:
            return cited
        if cite_key(cited) in keys:
            return sources[keys.index(cite_key(cited))]
    return None


def _written(note: str) -> str | None:
    match = _TEXT_URL.search(note)
    return safe_url(match.group().rstrip(".,;:!?")) if match else None


def _same_source(note: str, url: str) -> bool:
    written = _written(note)
    return written is not None and cite_key(written) == cite_key(url)


def _text_source(raw: str, sources: list[str]) -> str | None:
    """Advisor 2.7: o primeiro endereço escrito no texto, quando a ferramenta não anotou citação. Vale só se é uma
    fonte da ferramenta (mesmo cite_key) e devolve o endereço da ferramenta; mesmo host com outro caminho não vale
    (página de terceiro num host aberto)."""
    url = _written(raw)
    keys = [cite_key(source) for source in sources]
    return sources[keys.index(cite_key(url))] if url is not None and cite_key(url) in keys else None


_USAGE_INTS = ("day_n", "session_n", "fact_n")


def spend(
    usage: str | None,
    *,
    today: str,
    session_id: str,
    fact: bool,
    session_max: int = WEB_SESSION_MAX,
    day_max: int = WEB_DAY_MAX,
) -> str | None:
    """Conta um pedido antes do await. Devolve o novo texto de `advisor_web_usage`, ou None quando um teto chegou.
    Valor guardado que não lê é "teto do dia" (falha fechada)."""
    data: object = {}
    if usage is not None:
        try:
            data = json.loads(usage)
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    counts = {key: data.get(key, 0) for key in _USAGE_INTS}
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return None
    day_n = counts["day_n"] if data.get("day") == today else 0
    same = data.get("session") == session_id
    session_n = counts["session_n"] if same else 0
    fact_n = counts["fact_n"] if same else 0
    if session_n >= session_max or day_n >= day_max or (fact and fact_n >= FACT_WEB_CALLS_MAX):
        return None
    return json.dumps({"day": today, "day_n": day_n + 1, "session": session_id, "session_n": session_n + 1,
                       "fact_n": fact_n + int(fact)})


def used_today(usage: str | None, *, today: str, key: str, cap: int) -> int:
    """Conta de hoje num contador guardado ({"day", key}); a única leitura dos contadores do dia. Valor guardado que
    não lê conta como o teto (falha fechada)."""
    try:
        data = json.loads(usage) if usage is not None else {}
    except ValueError:
        return cap
    n = data.get(key, 0) if isinstance(data, dict) else None
    if type(n) is not int or n < 0:
        return cap
    return n if data.get("day") == today else 0


def spend_day(usage: str | None, *, today: str, day_max: int = ADVISOR_DAY_CALLS_MAX) -> str | None:
    """Conta uma chamada de modelo antes do await. Devolve o novo texto de `advisor_usage` ({"day", "n"}), ou None
    quando o teto do dia chegou (valor que não lê conta como teto)."""
    n = used_today(usage, today=today, key="n", cap=day_max)
    return None if n >= day_max else json.dumps({"day": today, "n": n + 1})
