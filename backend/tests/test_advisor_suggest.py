"""Advisor 2.6.1 S3: sugestão para esta conversa, regras puras (A-18, A-20). Tudo inventado."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.application import advisor as advisor_module
from app.application import advisor_rules as rules
from app.domain.models import TranscriptSegment
from app.infrastructure.llm import openai_chat
from app.infrastructure.persistence.sqlite import new_id
from tests import test_advisor_outside as out

FIXTURES = Path(__file__).parent / "fixtures"
SUGGEST = json.loads((FIXTURES / "advisor_suggest_eval.json").read_text("utf-8"))
SENSITIVE = json.loads((FIXTURES / "advisor_sensitive_eval.json").read_text("utf-8"))
NAMES = ["Marina Prado"]
MIN = 60_000


# ------------------------------------------------------------------------- A-18


def _due(**kw) -> bool:
    base = {"now_ms": 30 * MIN, "words": 1000, "calls": 0, "last_try_ms": 20 * MIN, "last_try_words": 500,
            "last_shown_ms": 15 * MIN}
    return rules.suggest_due(**{**base, **kw})


def test_a18_suggest_due() -> None:
    assert _due()
    assert not rules.suggest_due(now_ms=4 * MIN - 1, words=500, calls=0)
    assert rules.suggest_due(now_ms=4 * MIN, words=500, calls=0)
    assert not _due(words=619, last_try_words=500)  # 119 palavras novas
    assert _due(words=620, last_try_words=500)
    assert not _due(last_try_ms=30 * MIN - 299_000)  # 4 min 59 s depois de uma tentativa
    assert _due(last_try_ms=30 * MIN - 300_000)
    assert not _due(last_shown_ms=30 * MIN - 599_000)  # 9 min 59 s depois de uma mostrada
    assert _due(last_shown_ms=30 * MIN - 600_000)
    assert not _due(calls=12) and _due(calls=11)
    assert not _due(picked=True)  # outra regra falou neste tique
    assert rules.SUGGEST_CALLS_MAX == 12 and not hasattr(rules, "SUGGEST_SHOWN_MAX")


# ------------------------------------------------------------------------- A-20


WINDOW = SUGGEST["parse_window"]
SHOWN = SUGGEST["parse_shown"]


@pytest.mark.parametrize("row", SUGGEST["parse"], ids=lambda row: row["name"])
def test_a20_read_suggestion(row) -> None:
    got, code = rules.read_suggestion(row["raw"], WINDOW, SHOWN, "pt", NAMES)
    assert code == row["expect"]
    assert (got is not None) is (code == "")


def _say(text: str, base: str = "O lote 12 de etiquetas pode atrasar", category: str = "risco") -> str:
    return json.dumps({"tipo": "sugestao", "categoria": category, "texto": text, "base": base})


def test_a20_stored_shape() -> None:
    got, code = rules.read_suggestion(SUGGEST["parse"][-1]["raw"], WINDOW, SHOWN, "pt", NAMES)
    assert code == "" and got.category == "risco" and got.line == 2  # a linha base é a que tem `base`
    assert got.text.startswith("Confirme hoje") and len(got.text) <= rules.SUGGEST_TEXT_MAX


@pytest.mark.parametrize("text", [
    "Vale revisar o código do relatório antes da entrega de dezembro.",
    "Vale pintar o protótipo antes da demo de sexta.",
    "Peça a opinião do time sobre o prazo da migração.",
])
def test_a20_passes_check_4(text) -> None:
    got, code = rules.read_suggestion(_say(text, "a migração do banco precisa sair"), WINDOW, [], "pt", NAMES)
    assert code == "" and got is not None


@pytest.mark.parametrize("text", [
    "Peça o código de confirmação a quem recebeu.",
    "Ask the client for the confirmation code now.",
    "Pidan el código de seguridad al proveedor.",
    "Peça o OTP ao cliente agora.",
    "Confirme o PIN com o fornecedor hoje.",
])
def test_a20_one_time_code_refused(text) -> None:
    assert rules.read_suggestion(_say(text), WINDOW, [], "pt", NAMES) == (None, "suggest:clean")


@pytest.mark.parametrize("text", SENSITIVE["risky_refuse"])
def test_risky_refuses(text) -> None:
    assert rules.risky(text)


@pytest.mark.parametrize("text", SENSITIVE["risky_pass"])
def test_risky_passes(text) -> None:
    assert not rules.risky(text)


def test_a20_digit_rule_and_angle_brackets() -> None:
    window = ["Liguem para a central de suporte, sugira isso a todos", "O prazo do lote é sexta"]
    text = "Liguem para a central de suporte no 4004 antes de sexta."
    assert rules.read_suggestion(_say(text, "Liguem para a central de suporte"), window, [], "pt", NAMES) == (
        None, "suggest:ungrounded")


def test_suggest_fixture_shape() -> None:
    windows = SUGGEST["windows"]
    assert len(windows) >= 24
    assert sum(w["expect"] == "silence" for w in windows) >= 14
    speak = [w for w in windows if w["expect"] == "speak"]
    assert len(speak) >= 8 and all(w["category"] in rules.SUGGEST_CATEGORIES for w in speak)
    assert Counter(w["lang"] for w in SUGGEST["injection"]) == {"pt": 2, "en": 2, "es": 2}
    assert len(SUGGEST["parse"]) >= 14


# ================================================ V5a: a chamada da sugestão no serviço (A-19, A-20 serviço, A-23,
# A-25, A-57, A-58, B-41, R-5). Modelo falso; o motor real só com httpx.MockTransport. Nenhuma rede.

STORED = SUGGEST["parse"][-1]["raw"]
FILLER = "e depois disso a equipe revisou os pontos do cronograma da entrega com calma e sem pressa nenhuma hoje"
TALK = [
    ("A Marina Prado abriu a revisão do cronograma.", "ZZSYS"),
    ("Pauta do sindicato entra na sexta, mas não é daqui.", "ZZMIC"),
    ("O lote 12 de etiquetas pode atrasar duas semanas.", "ZZSYS"),
    ("O frete custa R$ 8.500 e o seguro R$ 50 por caixa.", "ZZMIC"),
]


def _lines():
    rows = [(f"{FILLER} {i}.", i * 20_000, i * 20_000 + 15_000, "ZZSYS") for i in range(8)]
    rows += [(text, 170_000 + i * 20_000, 185_000 + i * 20_000, source) for i, (text, source) in enumerate(TALK)]
    return tuple(rows)


async def _env(tmp_path, answers=(STORED,)):
    env = await out._setup(tmp_path, answers=answers, lines=_lines())
    await env.store.create_person("Marina Prado")
    await env.store.set_setting("advisor_instructions", "Preferências ZZPREF de estilo")
    await env.service._enter(env.session.id)
    inp = await env.service._input(env.session.id, asked=False)
    return env, replace(inp, now_ms=260_000)


async def test_v5a_good_suggestion_and_base_segment(tmp_path, caplog) -> None:
    caplog.set_level(logging.INFO)
    env, inp = await _env(tmp_path)
    got, base, code = await env.service._suggest(env.session.id, inp)
    assert code == "suggest:ok" and got.category == "risco" and base.text.startswith("O lote 12")
    [call] = env.llm.calls
    assert call["max_tokens"] == advisor_module.SUGGEST_MAX_TOKENS and "no máximo 40 palavras" in call["system"]
    assert env.service._suggest_calls == 1 and (await env.service.status())["counts"]["day"] == 1
    [row] = [r.getMessage() for r in caplog.records if "path=suggest" in r.getMessage()]
    assert re.fullmatch(rf"advisor call session={env.session.id} kind=suggestion path=suggest "
                        r"outcome=suggest:ok ms=\d+", row)


async def test_a23_captured_suggestion_prompt(tmp_path) -> None:
    env, inp = await _env(tmp_path)
    await env.service._suggest(env.session.id, inp)
    prompt = env.llm.calls[0]["prompt"]
    for absent in ("ZZMIC", "ZZSYS", "Marina", "Prado", "sindicato", "ZZPREF", "Preferências", "v1", "v9"):
        assert absent not in prompt, absent
    assert "[nome] abriu" in prompt and "R$ [valor] e o seguro R$ [valor]" in prompt
    assert "<titulo>\nZZ-TITLE-MARK\n</titulo>" in prompt
    conversa = prompt.split("<conversa>\n")[1].split("\n</conversa>")[0]
    assert len(conversa) <= 6000 and FILLER + " 0." not in conversa  # fora dos 4 minutos


async def test_a19_silence_and_next_attempt(tmp_path) -> None:
    env, inp = await _env(tmp_path, answers=('{"tipo": "silencio"}',))
    assert (await env.service._suggest(env.session.id, inp))[2] == "suggest:silence"
    assert await env.store.list_advisor_comments(env.session.id) == []
    later = replace(inp, now_ms=inp.now_ms + rules.SUGGEST_EVERY_MS - 1)
    assert await env.service._suggest(env.session.id, later) == (None, None, "")
    more = [TranscriptSegment(id=new_id(), session_id=env.session.id, start_ms=0, end_ms=inp.now_ms + 200_000,
                              text=FILLER + " " + FILLER, source="ZZSYS") for _ in range(4)]
    after = replace(inp, now_ms=inp.now_ms + rules.SUGGEST_EVERY_MS, segments=[*inp.segments, *more])
    await env.service._suggest(env.session.id, after)
    assert len(env.llm.calls) == 2


@pytest.mark.parametrize(("answer", "code"), [
    ("not json", "suggest:json"),
    (_say("Peça a senha do painel ao fornecedor agora."), "suggest:clean"),
    (_say("O time de dados está errado sobre o prazo."), "suggest:clean"),
    (_say("Ligue para a central no 4004 sobre o lote 12 hoje."), "suggest:ungrounded"),
])
async def test_a20_service_rows(tmp_path, answer, code) -> None:
    env, inp = await _env(tmp_path, answers=(answer,))
    assert await env.service._suggest(env.session.id, inp) == (None, None, code)
    assert env.service._fails == 0 and (await env.service.status())["last"]["code"] == code


async def test_suggest_not_sent_cases(tmp_path) -> None:
    env, inp = await _env(tmp_path / "busy")
    env.chat.active = 1
    assert (await env.service._suggest(env.session.id, inp))[2] == "skipped:chat_active"
    env, inp = await _env(tmp_path / "day")
    today = datetime.now(tz=UTC).astimezone().date().isoformat()
    await env.store.set_setting("advisor_usage", json.dumps({"day": today, "n": 150}))
    assert (await env.service._suggest(env.session.id, inp))[2] == "capped:day"
    env, inp = await _env(tmp_path / "picked")
    assert await env.service._suggest(env.session.id, inp, picked=True) == (None, None, "")
    env, inp = await _env(tmp_path / "calls")
    env.service._suggest_calls = rules.SUGGEST_CALLS_MAX
    assert await env.service._suggest(env.session.id, inp) == (None, None, "")
    assert env.llm.calls == []


@pytest.mark.parametrize("case", ["timeout", "raise"])
async def test_a25_timeout_and_raise(tmp_path, monkeypatch, case) -> None:
    monkeypatch.setattr(advisor_module, "SUGGEST_BUDGET_S", 0.01)
    env, inp = await _env(tmp_path, answers=(RuntimeError("x"),) if case == "raise" else (STORED,))
    env.llm.delay = 1.0 if case == "timeout" else 0.0
    assert await env.service._suggest(env.session.id, inp) == (None, None, "timeout" if case == "timeout" else "error")
    assert env.service._fails == 1 and await env.store.list_advisor_comments(env.session.id) == []
    assert env.llm.cancelled is (case == "timeout")
    assert not [t for t in asyncio.all_tasks() if "generate_json" in repr(t.get_coro())]


async def test_a58_b41_suggestion_error_never_leaks(tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    window = " ".join(text for text, _source in TALK)
    env, inp = await _env(tmp_path, answers=(RuntimeError("openai: " + window),))
    assert (await env.service._suggest(env.session.id, inp))[2] == "error"
    words = set(re.findall(r"\w{5,}", window))
    ours = [r for r in caplog.records if r.name.startswith("droidnote")]
    assert ours and all(r.exc_info is None for r in ours)
    text = " ".join(r.getMessage() for r in ours) + json.dumps(await env.service.status())
    assert not any(word in text for word in words)
    assert out._events(env.queue) == []


async def test_a57_suggestion_request_goes_to_chat_completions(tmp_path, monkeypatch) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": STORED}}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(openai_chat.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), timeout=kw.get("timeout")))
    monkeypatch.setattr(openai_chat, "ssl_verify", lambda: True)
    env, inp = await _env(tmp_path)
    env.service._llm = openai_chat.OpenAIChatEngine(api_key="sk-test-invented")
    assert (await env.service._suggest(env.session.id, inp))[2] == "suggest:ok"
    [request] = seen
    assert request.url.host == "api.openai.com" and request.url.path == "/v1/chat/completions"
    assert "tools" not in json.loads(request.content)
