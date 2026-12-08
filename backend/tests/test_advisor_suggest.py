"""Advisor 2.6.1 S3: sugestão para esta conversa, regras puras (A-18, A-20). Tudo inventado."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from app.application import advisor_rules as rules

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
