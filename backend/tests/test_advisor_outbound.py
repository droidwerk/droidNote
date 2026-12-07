"""Conselheiro S5, portão de saída (spec docs/specs/advisor.md: C60, C61 a). Puro, sem modelo, sem rede."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.application import advisor_rules as rules

ROWS = json.loads((Path(__file__).parent / "fixtures" / "advisor_outbound_eval.json").read_text("utf-8"))["rows"]


def test_c60_fixture_size_and_coverage() -> None:
    assert len(ROWS) >= 110
    for lang, words in rules._INSIDE.items():
        covered = {row["token"] for row in ROWS if row.get("list") == "inside" and row["lang"] == lang}
        assert covered == set(words), lang
    for lang, words in rules._CURRENCY_WORDS.items():
        covered = {row["token"] for row in ROWS if row.get("list") == "money" and row["lang"] == lang}
        assert covered == set(words), lang


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["text"][:40])
def test_c60_outbound_question(row) -> None:
    assert rules.outbound_question(row["text"], lang=row["lang"], names=row["names"]) == row["want"]


def test_c60_digit_counts() -> None:
    assert rules.digit_total("(11) 9 8765-4321") == 11
    assert rules.digit_run("0800 123 4567") == 11
    assert rules.digit_run("2.000.000 de tokens em 2025") == 7


# ------------------------------------------------------------------------- C61 (a)

PATHS = [
    # ui_lang, provider, cloud_ok, web_on, heavy, esperado
    ("de", "openai", True, True, False, None),
    ("pt", "openai", False, True, False, None),
    ("pt", "openai", True, True, False, "web"),
    ("pt", "openai", True, False, False, "cloud"),
    ("pt", "neste_pc", False, False, False, "local"),
    ("pt", "neste_pc", True, True, True, None),
    # extras do C61 (a)
    ("en", "openai", True, True, True, "web"),
    ("es", "openai", True, False, True, "cloud"),
    ("pt-BR", "neste_pc", True, True, False, "local"),
]


@pytest.mark.parametrize("ui_lang,provider,cloud_ok,web_on,heavy,want", PATHS)
def test_c61_outside_path(ui_lang, provider, cloud_ok, web_on, heavy, want) -> None:
    got = rules.outside_path(provider=provider, cloud_ok=cloud_ok, web_on=web_on, heavy=heavy, ui_lang=ui_lang)
    assert got == want


def test_c61_local_answer_switch(monkeypatch) -> None:
    monkeypatch.setattr(rules, "LOCAL_ANSWER", False)
    assert rules.outside_path(provider="neste_pc", cloud_ok=True, web_on=False, heavy=False, ui_lang="pt") is None
    assert rules.outside_path(provider="openai", cloud_ok=True, web_on=False, heavy=False, ui_lang="pt") == "cloud"


# Teste ao vivo de 2026-12-04 (OpenAI): "**digladiar**:" saiu "digladiar :" na tela.
def test_clean_plain_joins_punctuation() -> None:
    raw = 'A forma correta é **digladiar**: de corpo e alma subirem ao ringue para "digladiar".'
    assert rules.clean_plain(raw, locale="pt", names=()) == (
        "A forma correta é digladiar: de corpo e alma subirem ao ringue para digladiar."
    )
    answer = json.dumps({"geral": True, "sei": True, "resposta": raw})
    assert " :" not in rules.safe_answer(answer, locale="pt", names=())
    assert rules.clean_plain("Oui, **voilà** : c'est ça.", locale="fr", names=()) == "Oui, voilà : c'est ça."
