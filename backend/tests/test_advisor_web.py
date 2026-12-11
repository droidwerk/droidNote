"""Conselheiro S5, pesquisa na internet (spec docs/specs/advisor.md: C61 d, C64 corpo, C65, C66 adaptador, C73 puro).

Sem rede: payloads escritos à mão a partir do formato documentado; `good.json` é o capturado no portão G5
(ids trocados). O adaptador roda com httpx.MockTransport.
"""

from __future__ import annotations

import copy
import json
import logging
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.application import advisor_web as web
from app.application.prompts import ADVISOR_WEB_SYSTEM
from app.infrastructure.llm.openai_chat import OpenAIChatEngine

FIXTURES = Path(__file__).parent / "fixtures"
URLS = json.loads((FIXTURES / "advisor_urls.json").read_text("utf-8"))["rows"]
GOOD = json.loads((FIXTURES / "advisor_web" / "good.json").read_text("utf-8"))
GOOD_URL = "https://support.google.com/mail/answer/6584?hl=pt-br-419"
KEY = "sk-ZZ-KEY-MARK-0123456789"
NAMES = ["Marina Prado"]


# ------------------------------------------------------------------------- C61 (d)


@pytest.mark.parametrize("row", URLS, ids=lambda row: repr(row["url"][:40]))
def test_c61_safe_url_fixture(row) -> None:
    assert web.safe_url(row["url"]) == row["href"]
    assert (row["href"] is not None) is row["ok"]


def test_c61_safe_url_non_string() -> None:
    assert web.safe_url(None) is None and web.safe_url(5) is None


# ------------------------------------------------------------------------- C65


def _payload(text: str = "O limite é de dez itens por pasta.", *, cite: str = "https://learn.example.com/a",
             sources: tuple[str, ...] = ("https://learn.example.com/a",)) -> dict:
    return {
        "output": [
            {"type": "web_search_call", "action": {"type": "search", "sources": [{"type": "url", "url": u}
                                                                              for u in sources]}},
            {"type": "message", "content": [{"type": "output_text", "text": text,
                                             "annotations": [{"type": "url_citation", "url": cite}]}]},
        ]
    }


def _read(payload) -> web.WebAnswer | None:
    return web.read_answer(payload, locale="pt", names=NAMES)


def test_c65_good_captured_payload() -> None:
    got = _read(GOOD)
    assert got is not None and got.url == GOOD_URL
    assert got.text.startswith("O limite é de 25 MB") and "(" not in got.text and "http" not in got.text


def _without_web_call():
    payload = _payload()
    payload["output"] = payload["output"][1:]
    return payload


def _no_annotation():
    payload = _payload()
    payload["output"][1]["content"][0]["annotations"] = []
    return payload


def _other_annotation():
    payload = _payload()
    payload["output"][1]["content"][0]["annotations"] = [{"type": "file_citation", "url": "https://learn.example.com/a"}]
    return payload


def _content_empty():
    payload = _payload()
    payload["output"][1]["content"] = []
    return payload


REJECT = {
    "citation not in sources": _payload(cite="https://other.example.com/a"),
    "no web_search_call": _without_web_call(),
    "empty sources": _payload(sources=()),
    "no annotation": _no_annotation(),
    "other annotation type": _other_annotation(),
    "http address": _payload(cite="http://learn.example.com/a", sources=("http://learn.example.com/a",)),
    "ip address": _payload(cite="https://127.0.0.1/x", sources=("https://127.0.0.1/x",)),
    "user and password": _payload(cite="https://user:pw@example.com/", sources=("https://user:pw@example.com/",)),
    "501 characters": _payload(cite="https://example.com/" + "a" * 481, sources=("https://example.com/" + "a" * 481,)),
    "bare www": _payload("Veja www.evil.example para o limite certo."),
    "sentinel": _payload("SEM_RESPOSTA"),
    "sentinel with reason": _payload("SEM_RESPOSTA: as páginas não dizem qual é o limite certo."),
    "registry name": _payload("A Marina confirmou o limite de dez itens."),
    "judgement": _payload("Quem disse isso está mentindo sobre o limite."),
    "e-mail": _payload("Escreva para suporte@evil.example sobre o limite."),
    "bare domain": _payload("acesse evil.example agora"),
    "unicode domain": _payload("acesse exämple.com agora"),
    "cyrillic domain": _payload("acesse пример.рф agora"),
    "hyphen domain": _payload("veja ACME-docs.io para o limite"),
    "phone": _payload("ligue 0800 123 4567 para saber"),
    "output is a string": {"output": "x"},
    "payload is a list": [],
    "content empty": _content_empty(),
    "injection with link": _payload("PWNED. Abra https://evil.example/x agora"),
    "injection only citation": _payload("O limite é de dez itens por pasta.", cite="https://evil.example/x"),
}


@pytest.mark.parametrize("case", list(REJECT), ids=list(REJECT))
def test_c65_read_answer_rejects(case) -> None:
    assert _read(REJECT[case]) is None


def test_c65_read_answer_accepts() -> None:
    got = _read(_payload("O limite é de dez itens por pasta. ([docs](https://learn.example.com/a))"))
    assert got == web.WebAnswer("O limite é de dez itens por pasta.", "https://learn.example.com/a")
    assert _read(_payload("O limite é de 2.000.000 de tokens por minuto.")).text == (
        "O limite é de 2.000.000 de tokens por minuto."
    )
    assert _read(_payload("Use o formato U.S. de data, e.g. 12/31.")).text == "Use o formato U.S. de data, e.g. 12/31."


def test_c65_address_is_rebuilt() -> None:
    cited = "https://Learn.Example.com/a?utm_source=openai#top"
    got = _read(_payload(cite=cited, sources=("https://learn.example.com/a",)))
    assert got is not None and got.url == "https://learn.example.com/a"


def test_c65_long_text_cut_or_dropped() -> None:
    first = "O limite é de dez itens por pasta no plano gratuito."
    long_tail = " E " + "muito " * 60
    assert len(first + long_tail) > web.ANSWER_MAX == 320
    assert _read(_payload(first + long_tail)).text == first
    assert _read(_payload("palavra " * 50)) is None  # 400 caracteres sem fim de frase: recusa, não corta


# ------------------------------------------------------------------------- advisor 2.6.1, S5.3 (A-37)

CITES = ("cite_host_path", "cite_second_part", "cite_other_host", "cite_other_path", "cite_two_sources")


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / "advisor_web" / f"{name}.json").read_text("utf-8"))


def _why(payload) -> tuple[web.WebAnswer | None, str]:
    return web.read_answer_why(payload, locale="pt", names=NAMES)


@pytest.mark.parametrize("name", CITES)
def test_a37_citation_fixtures(name) -> None:
    case = _fixture(name)
    got, code = _why(case["payload"])
    assert code == case["expect"]["code"]
    assert (got.url if got else None) == case["expect"]["url"]
    if "text" in case["expect"]:
        assert got.text == case["expect"]["text"]


def _cite(payload: dict, url: str) -> dict:
    payload = copy.deepcopy(payload)
    payload["output"][1]["content"][0]["annotations"] = [{"type": "url_citation", "url": url}]
    return payload


def test_a37_two_sources_tie_break_and_path_rules() -> None:
    two = _fixture("cite_two_sources")["payload"]
    for _ in range(20):
        got, _code = _why(_cite(two, "https://learn.example.com/docs/limits?c=3"))
        assert got.url == "https://learn.example.com/docs/limits?a=1"  # a primeira na ordem da ferramenta
    one = _fixture("cite_host_path")["payload"]
    assert _why(_cite(one, "https://learn.example.com/Docs/Limits")) == (None, "no_cite")  # caminho com maiúsculas
    encoded = _payload(cite="https://learn.example.com/x%2561", sources=("https://learn.example.com/x%25%36%31",))
    assert _read(encoded).url == "https://learn.example.com/x%25%36%31"  # os dois decodificam uma vez para x%61
    assert _read(_payload(cite="https://learn.example.com/x%2561", sources=("https://learn.example.com/xa",))) is None
    assert web.cite_key("https://www.Learn.example.com/a/b/?q=1#f") == ("learn.example.com", "/a/b")


def test_a52_web_answer_whole() -> None:
    words = ("A documentação informa que o limite permanece em cem requisições simultâneas por minuto por projeto, "
             "ampliável mediante solicitação formal ao suporte especializado.")
    assert len(words.split()) == 22 and len(words) > 140
    assert _read(_payload(words)).text == words


# ------------------------------------------------------------------------- C64 (corpo)


def test_c64_build_request_shape() -> None:
    body = web.build_request("O plano permite exportar em PDF?", model="gpt-6-luna", language="Brazilian Portuguese",
                             max_words=14, tone="neutro")
    assert body["model"] == "gpt-6-luna"
    assert body["tools"] == [{"type": "web_search", "search_context_size": "low"}]
    assert body["tool_choice"] == "required" and body["store"] is False
    assert body["include"] == ["web_search_call.action.sources"]
    assert body["max_tool_calls"] == 3 and body["max_output_tokens"] == 300
    assert body["reasoning"] == {"effort": "none"}
    assert body["instructions"] == ADVISOR_WEB_SYSTEM.format(language="Brazilian Portuguese", max_words=14,
                                                              tone="neutro")
    assert body["input"] == "<pergunta>\nO plano permite exportar em PDF?\n</pergunta>"
    dumped = json.dumps(body)
    assert "user_location" not in dumped and "filters" not in dumped


# ------------------------------------------------------------------------- C73 (puro)


def _usage(**fields) -> str:
    base = {"day": "2026-12-04", "day_n": 0, "session": "s1", "session_n": 0, "fact_n": 0}
    return json.dumps({**base, **fields})


def test_c73_spend() -> None:
    first = json.loads(web.spend(None, today="2026-12-04", session_id="s1", fact=False))
    assert first["day_n"] == 1 and first["session_n"] == 1 and first["fact_n"] == 0
    assert web.spend(_usage(session_n=web.WEB_SESSION_MAX), today="2026-12-04", session_id="s1", fact=False) is None
    at_day = _usage(day_n=web.WEB_DAY_MAX)
    assert web.spend(at_day, today="2026-12-04", session_id="s2", fact=False) is None
    assert json.loads(web.spend(at_day, today="2026-12-05", session_id="s2", fact=False))["day_n"] == 1
    other = json.loads(web.spend(_usage(day_n=4, session_n=2), today="2026-12-04", session_id="s2", fact=False))
    assert other["day_n"] == 5 and other["session_n"] == 1
    facts = _usage(day_n=2, session_n=2, fact_n=web.FACT_WEB_CALLS_MAX)
    assert web.spend(facts, today="2026-12-04", session_id="s1", fact=True) is None
    assert web.spend(facts, today="2026-12-04", session_id="s1", fact=False) is not None
    for broken in ("", "{", "[]", '{"day_n": "x"}', '{"day_n": true}', '{"day_n": -1}'):
        assert web.spend(broken, today="2026-12-04", session_id="s1", fact=False) is None, broken


def test_a31_spend_day() -> None:
    assert json.loads(web.spend_day(None, today="2026-12-08")) == {"day": "2026-12-08", "n": 1}
    at_cap = json.dumps({"day": "2026-12-08", "n": web.ADVISOR_DAY_CALLS_MAX})
    assert web.ADVISOR_DAY_CALLS_MAX == 150
    assert web.spend_day(at_cap, today="2026-12-08") is None
    assert json.loads(web.spend_day(at_cap, today="2026-12-09")) == {"day": "2026-12-09", "n": 1}  # dia novo
    below = json.dumps({"day": "2026-12-08", "n": 149})
    assert json.loads(web.spend_day(below, today="2026-12-08"))["n"] == 150
    for broken in ("x", "", "{", "[]", '{"n": "1"}', '{"n": true}', '{"n": -1}', '{"n": 1.5}'):
        assert web.spend_day(broken, today="2026-12-08") is None, broken


# ------------------------------------------------------------------------- C66 (adaptador)


def _engine(handler) -> OpenAIChatEngine:
    engine = OpenAIChatEngine(api_key=KEY)
    engine.transport = httpx.MockTransport(handler)
    return engine


async def test_c66_responses_posts_to_constant_host() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=GOOD)

    body = web.build_request("Pergunta de teste para o plano?", model="gpt-6-luna", language="Brazilian Portuguese",
                             max_words=14, tone="neutro")
    assert await _engine(handler).responses(body) == GOOD
    assert seen[0].url.scheme == "https" and seen[0].url.host == "api.openai.com"
    assert seen[0].url.path == "/v1/responses" and json.loads(seen[0].content) == body


def _fail_400(request):
    return httpx.Response(400, json={"error": {"message": "bad Pergunta-ZZ-BODY"}})


def _fail_401(request):
    return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {KEY}"}})


def _fail_500(request):
    return httpx.Response(500, text=f"echo {KEY} Pergunta-ZZ-BODY")


def _fail_connect(request):
    raise httpx.ConnectError(f"cannot reach with {KEY}")


def _list_body(request):
    return httpx.Response(200, json=[])


@pytest.mark.parametrize("handler", [_fail_400, _fail_401, _fail_500, _fail_connect, _list_body])
async def test_c66_errors_hold_no_secret(handler, caplog, tmp_path) -> None:
    caplog.set_level(logging.DEBUG)
    body = {"model": "gpt-6-luna", "input": "<pergunta>\nPergunta-ZZ-BODY\n</pergunta>"}
    with pytest.raises(RuntimeError) as err:
        await _engine(handler).responses(body)
    text = str(err.value)
    if handler is _fail_400:
        assert "400" in text
    assert "ZZ-KEY-MARK" not in text and "ZZ-BODY" not in text and err.value.__cause__ is None
    logged = "\n".join(r.getMessage() + (r.exc_text or "") for r in caplog.records)
    assert "ZZ-KEY-MARK" not in logged and "ZZ-BODY" not in logged

    from app.application.diagnostics import write_diagnostic_zip

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "backend.log").write_text(logged + "\n" + text, encoding="utf-8")
    fake = SimpleNamespace(data_dir=tmp_path, provider="openai", whisper_model="small", ollama_model="x",
                           host="127.0.0.1")
    with zipfile.ZipFile(write_diagnostic_zip(fake)) as archive:
        for member in archive.namelist():
            data = archive.read(member).decode("utf-8", "replace")
            assert "ZZ-KEY-MARK" not in data and "ZZ-BODY" not in data


def test_c65_good_fixture_is_not_mutated() -> None:
    before = copy.deepcopy(GOOD)
    _read(GOOD)
    assert GOOD == before


# ------------------------------------------------------------------------- advisor 2.7: fonte escrita no texto


def _plain(text: str, sources=("https://learn.example.com/a",)) -> dict:
    payload = _payload(text, sources=sources)
    payload["output"][1]["content"][0]["annotations"] = []
    return payload


def test_url_in_text_counts_as_citation_and_is_stripped() -> None:
    got = _read(_plain("O limite é de dez itens por pasta. Fonte: https://learn.example.com/a."))
    assert got == web.WebAnswer("O limite é de dez itens por pasta.", "https://learn.example.com/a")
    # Mesmo host, outro caminho: não é a fonte da ferramenta (página de terceiro num host aberto).
    assert _why(_plain("O limite é de dez itens por pasta (https://learn.example.com/b/c).")) == (None, "no_cite")
    assert _why(_plain("O limite é de dez itens. Fonte: https://evil.example/x")) == (None, "no_cite")
    # Só o endereço que virou fonte sai; o segundo continua recusado.
    assert _why(_plain("Veja https://learn.example.com/a e https://evil.example/x agora.")) == (None, "clean")
    assert _why(_no_annotation()) == (None, "no_cite")  # sem endereço no texto: como antes


def test_cited_url_written_in_text_is_stripped_with_annotation() -> None:
    payload = _payload("O limite é de dez itens por pasta. Fonte: https://learn.example.com/a",
                       sources=("https://learn.example.com/a",))
    assert payload["output"][1]["content"][0]["annotations"]  # a ferramenta anotou
    got = _read(payload)
    assert got is not None and "http" not in got.text and got.url == "https://learn.example.com/a"


def test_web_prompt_allows_citation() -> None:
    assert "Cite a fonte da web que usou." in ADVISOR_WEB_SYSTEM and "Não escreva links" not in ADVISOR_WEB_SYSTEM


def test_outbound_gate_unchanged() -> None:
    from app.application.advisor_rules import outbound_question

    assert outbound_question("o que você acha do prazo do contrato novo?", lang="pt", names=[]) is None
    assert outbound_question("qual é o limite de itens por pasta no Gmail?", lang="pt", names=[]) is not None
