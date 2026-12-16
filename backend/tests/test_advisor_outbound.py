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


# ------------------------------------------------------------------------- advisor 2.6.1 S5.2 (A-35, A-36)


@pytest.mark.parametrize("row", [row for row in ROWS if "code" in row], ids=lambda row: row["text"][:40])
def test_a35_refusal_code(row) -> None:
    assert rules.outbound_question_why(row["text"], lang=row["lang"], names=row["names"]) == (None, row["code"])


def test_a35_prefix_only_words_pass_and_codes() -> None:
    assert sum(row.get("a35") == "prefix only" for row in ROWS) >= 5
    why = rules.outbound_question_why
    assert why("O plano permite exportar em PDF?", lang="de", names=[]) == (None, "gate:lang")
    assert why("Permite exportar em PDF?", lang="pt", names=[]) == (None, "gate:short")
    assert why("O plano permite exportar " + "muito " * 40 + "?", lang="pt", names=[]) == (None, "gate:long")
    assert why("A Marina já aprovou o orçamento do plano?", lang="pt", names=["Marina Prado"]) == (None, "gate:name")
    assert why("O plano tem suporte em www.exemplo.com hoje?", lang="pt", names=[]) == (None, "gate:link")
    assert why("O protocolo 123456 já foi aprovado pelo suporte?", lang="pt", names=[]) == (None, "gate:digits")
    assert why("O plano custa mais de R$ 1.500 por mês?", lang="pt", names=[]) == (None, "gate:money")
    ok = "Qual o limite de contas por organização no plano gratuito?"
    assert why(ok, lang="pt", names=[]) == (ok, "")


def test_a36_inside_has_no_prefix_rule() -> None:
    source = (Path(rules.__file__)).read_text(encoding="utf-8")
    body = source[source.index("def _inside("):source.index("def _money(")]
    assert "_same" not in body


# ------------------------------------------------------------------------- advisor 2.6.1 S5.5 (A-39)

Q = "Qual o limite de requisições por minuto da API pública?"


def _seg(i, text, start_s, end_s, cluster):
    from app.domain.models import TranscriptSegment

    return TranscriptSegment(id=f"s{i}", session_id="S", start_ms=int(start_s * 1000), end_ms=int(end_s * 1000),
                             text=text, speaker_cluster=cluster, source="loopback")


def _kinds_at(segments, now_s, *, path="cloud") -> list[str]:
    inp = rules.RuleInput(segments=segments, now_ms=int(now_s * 1000), mine=lambda s: False, can_tell_user=True,
                          pending=(), minutes_left=None, lang="pt", outside_path=path)
    return [c.kind for c in rules.candidates(inp)]


def test_a39_outside_wait_and_answer_rule() -> None:
    asked = [_seg(0, Q, 0, 5, "v1")]
    assert "outside" not in _kinds_at(asked, 5 + 14)
    assert "outside" in _kinds_at(asked, 5 + 15)
    later = [
        ("Não sei, vou ver isso depois.", True),
        ("O limite é 100 por minuto.", False),  # número
        ("Acho que o limite muda com o plano.", False),  # palavra em comum
        ("Vamos falar agora do evento de fim de ano com o time todo.", True),  # 10 palavras sem relação
    ]
    for text, stays in later:
        segs = asked + [_seg(1, text, 8, 11, "v2")]
        assert ("outside" in _kinds_at(segs, 5 + 15)) is stays, text
    late = asked + [_seg(1, "O limite é 100 por minuto.", 5 + 21, 5 + 24, "v2")]
    assert "outside" in _kinds_at(late, 5 + 30)  # começou 21 s depois: não conta


def test_a39_question_template_keeps_its_rule() -> None:
    asked = [_seg(0, Q, 0, 5, "v1")]
    assert "question" not in _kinds_at(asked, 5 + 39, path=None)
    assert "question" in _kinds_at(asked, 5 + 40, path=None)
    answered = asked + [_seg(1, "Não sei, vou ver isso depois.", 8, 11, "v2")]
    assert "question" not in _kinds_at(answered, 5 + 40, path=None)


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
