"""Conselheiro, portão de saída da pergunta à pesquisa e máscara. Puro, sem modelo, sem rede."""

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


def test_clean_plain_joins_punctuation() -> None:
    raw = 'A forma correta é **digladiar**: de corpo e alma subirem ao ringue para "digladiar".'
    assert rules.clean_plain(raw, locale="pt", names=()) == (
        "A forma correta é digladiar: de corpo e alma subirem ao ringue para digladiar."
    )
    assert rules.clean_plain("Oui, **voilà** : c'est ça.", locale="fr", names=()) == "Oui, voilà : c'est ça."


# ------------------------------------------------------------------------- máscara com índice


def test_mask_reversible_roundtrip() -> None:
    masks = rules.Masks()
    masks.people["raul tessa"] = 0  # quem usa o app
    line = "A Marina Prado disse que o frete custa R$ 8.500 e o seguro R$ 50; o Tessa confirma 12345678."
    out = rules.mask_outbound(line, ["Marina Prado", "Raul Tessa"], "pt", masks)
    assert out == ("A [P1] disse que o frete custa R$ [valor1] e o seguro R$ [valor2]; o [VOCÊ] confirma "
                   "[valor3].")
    again = rules.mask_outbound("O seguro R$ 50 continua com a Marina.", ["Marina Prado"], "pt", masks)
    assert again == "O seguro R$ [valor2] continua com a [P1]."  # mesmo valor, mesmo token
    assert masks.unmask("Diga: o frete de R$ [valor1] fica com [P1].") == "Diga: o frete de R$ 8.500 fica com Marina Prado."
    assert "Marina" not in out and "8.500" not in out and "12345678" not in out
    # Sem `masks`: os tokens sem índice.
    assert rules.mask_outbound(line, ["Marina Prado"], "pt") .startswith("A [nome] [nome] disse")


# ------------------------------------------------------------------------- colchetes escritos e nomes parecidos


def test_bracketed_money_and_numbers_still_masked() -> None:
    """Texto entre colchetes escrito por alguém não é token da máscara: dinheiro e número longo saem mascarados."""
    assert "45.000" not in rules.mask_outbound("O contrato custa [R$ 45.000] por mês", [], "pt", rules.Masks())
    assert "45.000" not in rules.mask_outbound("O contrato custa [R$ 45.000] por mês", [], "pt")
    assert "11987654321" not in rules.mask_outbound("Telefone [11987654321] do suporte", [], "pt", rules.Masks())


def _me(names_first: str = "Raul Tessa") -> rules.Masks:
    masks = rules.Masks()
    masks.people[rules.task_key(names_first)] = 0
    masks.back["[VOCÊ]"] = names_first
    masks.me = rules.self_tokens(names_first)
    return masks


def test_full_name_of_another_person_wins_over_user_name_word() -> None:
    masks = _me()
    out = rules.mask_outbound("Raul Prado vai mandar amanhã.", ["Raul Tessa", "Raul Prado"], "pt", masks)
    assert out == "[P1] vai mandar amanhã." and masks.unmask(out) == "Raul Prado vai mandar amanhã."
    masks = _me()
    out = rules.mask_outbound("Marina Tessa, pode revisar?", ["Raul Tessa", "Marina Tessa"], "pt", masks)
    assert out == "[P1], pode revisar?" and masks.unmask(out) == "Marina Tessa, pode revisar?"
    # O nome inteiro de quem usa o app continua [VOCÊ].
    assert rules.mask_outbound("Raul Tessa, pode revisar?", ["Raul Tessa", "Marina Tessa"], "pt", _me()) == (
        "[VOCÊ], pode revisar?")


def test_word_shared_by_two_people_never_unmasks_to_the_wrong_one() -> None:
    masks = _me()
    out = rules.mask_outbound("Raul, pode revisar?", ["Raul Tessa", "Raul Prado"], "pt", masks)
    assert out == "[nome], pode revisar?" and "[nome]" not in masks.back
    assert masks.unknown("Diga: [nome], está revisado.")  # o modelo que repete [nome] é recusado
    # Palavra de uma pessoa só: o token dela.
    assert rules.mask_outbound("O Prado confirma.", ["Raul Tessa", "Raul Prado"], "pt", masks) == "O [P1] confirma."


def test_calls_user_known_wide_matches() -> None:
    """Risco aceito (spec advisor-2.7): o nome contido numa palavra maior também chama ("Contessa" por "Tessa",
    "Raulino" por "Raul"). Se mudar, mude de propósito."""
    tokens = rules.self_tokens("Raul Tessa")
    assert rules._calls_user("contessa", tokens) and rules._calls_user("raulino", tokens)


# ------------------------------------------------------------------------- tokens no texto do parceiro


def _partner(masks: rules.Masks, text: str, action: str = "responder", fontes=("conversa",), names=()) -> tuple:
    ctx = rules.PartnerCtx(trigger="pedido", kinds=frozenset(rules.PARTNER_KINDS), masks=masks, names=names)
    return rules.read_partner(json.dumps({"acao": action, "texto": text, "fontes": list(fontes)}), ctx)


def test_unknown_bracket_still_dropped() -> None:
    masks = rules.Masks()
    rules.mask_outbound("O frete custa R$ 8.500 e o lote sai na sexta.", [], "pt", masks)
    got, code = _partner(masks, "O frete de R$ [valor1] já está fechado e o lote sai na sexta.")
    assert code == "" and got.text == "O frete de R$ 8.500 já está fechado e o lote sai na sexta."
    assert _partner(masks, "Confirme com [nome] o frete de R$ [valor1] desta semana.")[1] == "partner:token"
    assert _partner(masks, "O frete de R$ [valor7] já está fechado e o lote sai.")[1] == "partner:token"


def test_speaker_labels_voce_and_pn_never_names() -> None:
    from app.application.prompts import advisor_partner_prompt
    from app.domain.models import TranscriptSegment

    masks = rules.Masks()
    masks.people["raul tessa"] = 0
    window = [TranscriptSegment(id=f"s{i}", session_id="S", start_ms=i * 10_000, end_ms=i * 10_000 + 5000,
                                text=text, source="loopback") for i, text in enumerate(
        ["Carla Mota abriu a pauta do projeto.", "Raul, você consegue mandar a planilha?"])]
    labels = [masks.person("carla mota", "Carla Mota"), "[VOCÊ]"]
    prompt, _sent = advisor_partner_prompt(window, labels=labels, now_ms=20_000, trigger="pergunta_para_voce",
                                           trigger_id="s1", names=["Carla Mota", "Raul Tessa"], masks=masks)
    conversa = prompt.split("<conversa>\n")[1].split("\n</conversa>")[0].splitlines()
    assert conversa == ["[-0:20] [P1]: [P1] abriu a pauta do projeto.",
                        ">> [-0:10] [VOCÊ]: [VOCÊ], você consegue mandar a planilha?"]
    assert "Carla" not in prompt and "Raul" not in prompt and "Tessa" not in prompt
    assert prompt.split("<gatilho>\n")[1].startswith("pergunta_para_voce\n>> [-0:10] [VOCÊ]: ")


def test_person_token_as_listener_only_in_an_answer() -> None:
    masks = rules.Masks()
    rules.mask_outbound("Marina Prado: o lote sai na sexta e o frete já foi fechado.", ["Marina Prado"], "pt", masks)
    got, code = _partner(masks, "[P1], o lote sai na sexta e o frete já foi fechado.")
    assert code == "" and got.text.startswith("Marina Prado, o lote")
    ctx_docs = ("doc1",)
    masks.value("doc", "Contrato")
    for action in ("corrigir", "alertar"):
        assert _partner(masks, "O prazo registrado do lote com [P1] é sexta.", action, ctx_docs)[1] in (
            "partner:person", "partner:source")


def test_token_in_an_answer_needs_a_source() -> None:
    masks = rules.Masks()
    masks.person("voice:v1", "Voz 1")
    masks.person("voice:v2", "Voz 2")
    got, code = _partner(masks, "[P2], o lote sai na sexta-feira.")
    assert code == "" and got.text == "Voz 2, o lote sai na sexta-feira."
    assert _partner(masks, "[P2], o lote sai na sexta-feira.", fontes=())[1] == "partner:source"
    assert _partner(masks, "O lote sai na sexta-feira com certeza.", fontes=())[1] == ""
