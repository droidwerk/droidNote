"""Registros de outras reuniões, regras puras: palavras de conteúdo, atas, números e a escolha para <reunioes>.
Tudo inventado."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from pathlib import Path

import pytest

from app.application import advisor_rules as rules
from app.application import sessions
from app.application.advisor_rules import (
    Record,
    content_words,
    minutes_records,
    numbers,
    rank_meetings,
    record_lang,
    render,
)
from app.application.brief import TITLE_MATCH, title_similarity
from app.application.task_autodone import _words
from app.core.i18n import UI_LANGUAGES, ui_message

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "advisor_recall_eval.json").read_text(encoding="utf-8"))
T0 = datetime.fromisoformat("2026-11-01T10:00:00+00:00")


def _records() -> list[Record]:
    out: list[Record] = []
    for sid, conv in FIXTURE["conversations"].items():
        started = datetime.fromisoformat(conv["started_at"])
        out += minutes_records(sid, started, conv["notes"], conv["decisions"])
        out += [Record("task", sid, tid, text, started, raw=text) for tid, text in conv["tasks"]]
        out += [Record("segment", sid, gid, text, started, ms=0, raw=text) for gid, text in conv["segments"]]
    return out


RECORDS = _records()


# ------------------------------------------------------------------------- C49

CASES = FIXTURE["cases"]


def test_c49_fixture_shape() -> None:
    assert len(CASES) >= 24
    assert sum(c["expect"] is None for c in CASES) >= 12
    kinds = {c["expect"][0] for c in CASES if c["expect"]}
    assert kinds == {"decision", "minutes", "task", "segment"}


DF, DOCS = rules.doc_freq(RECORDS)


def _near(live: dict) -> list[Record]:
    """Proximidade de cada conversa ao caso (pasta +2, série +1), como advisor_recall.load faz (C1)."""
    out = []
    for record in RECORDS:
        conv = FIXTURE["conversations"][record.session_id]
        near = 2 if live.get("folder") and live["folder"] == conv.get("folder") else 0
        near += title_similarity(live.get("title", ""), conv.get("title", "")) >= TITLE_MATCH
        out.append(dataclasses.replace(record, proximity=near))
    return out


def test_c49_content_words_and_lang() -> None:
    words = content_words("o Arquivo Norte aceita RAG pela API nova?", [])
    assert {"rag", "api"} <= words and not any(len(w) <= 2 for w in words)
    assert not {"rag", "api"} & content_words("o arquivo aceita rag pela api?", [])
    der = content_words("Der Termin ist fix", [])
    assert "termin" in der and not {"der", "ist"} & der
    assert record_lang("pt-BR", "") == "pt"
    assert record_lang(None, "es") == "es"
    assert record_lang("de", "pt") is None
    assert record_lang(None, "") is None and record_lang(None, "auto") is None
    assert _words("RAG API") == set()  # a regra de tarefas não mudou
    assert "con" not in sessions._STOPWORDS  # a lista de busca não foi editada (só a regra das siglas protege)


def test_c49_minutes_records() -> None:
    conv = FIXTURE["conversations"]["A"]
    found = minutes_records("A", T0, conv["notes"], conv["decisions"])
    texts = {r.text: r.kind for r in found}
    assert texts["Entrega da proposta ao cliente no dia 15"] == "decision"
    assert texts["Migração do servidor de arquivos adiada para janeiro"] == "minutes"
    assert "Cronograma lançamento definido" not in texts and "Decisões" not in texts
    assert all(r.raw is conv["notes"] for r in found)


# ------------------------------------------------------------------------- C50

DECISION = Record("decision", "A", None, "Entrega da proposta ao cliente no dia 15", T0, raw="ata")
LINE = "a entrega da proposta ao cliente ficou para o dia 20 então"


def test_c50_numbers() -> None:
    assert numbers("15/12 às 09h") == {"15", "12", "9"}


STEMS = ("errad", "errou", "incorret", "wrong", "incorrect", "mistake", "equivoc", "falsch", "faux", "sbagli", "ошиб")
KEYS = ("advisor_recall_decision", "advisor_recall_minutes", "advisor_recall_task", "advisor_recall_segment",
        "advisor_fact_record")


@pytest.mark.parametrize("locale", sorted(UI_LANGUAGES))
def test_c50_templates(locale) -> None:
    for key in KEYS:
        template = ui_message(locale, key)
        assert template != key and not any(stem in template.casefold() for stem in STEMS)
    for kind in ("decision", "minutes", "task", "segment"):
        record = Record(kind, "A", None, "x" * 400, T0, raw="r")
        for rule_kind in ("recall", "fact"):
            text = render(rules.Candidate(rule_kind, "k", {"quote": "{x} " + "y" * 400}, 0, "r", record), locale)
            assert "{" not in text.replace("{x}", "") and len(text) <= rules.TEXT_MAX


# ------------------------------------------------------------------------- falas inventadas

GATEWAY = ("Foi levantada a possibilidade de criar futuramente um portal único de fornecedores para reunir os pedidos "
           "e apoiar o controle de custos; Rui considerou que o passado recente mostra gasto alto com pedidos repetidos.")
BUSINESS = [Record("minutes", "G", None, text, T0, raw=text) for text in (
    GATEWAY,
    "Consultoria virtual contratada para o projeto de dados",
    "Mentoria corporativa começa em janeiro para os gerentes",
    "Desempenho do time essencial para renovar o contrato",
    "Realocação temporária da equipe durante a reforma",
    "Sentença judicial sobre o produto natural foi recebida",
)]


def test_quote_never_cut_mid_sentence() -> None:
    quote = rules._one_line(GATEWAY)
    assert quote == GATEWAY and len(quote) <= rules.QUOTE_MAX  # 2.6.1 S7: a linha inteira, sem "…"
    long_gateway = GATEWAY + " " + "Outra frase longa do registro sobre custos e chamadas repetidas. " * 7
    assert rules._one_line(long_gateway).endswith("repetidas.")  # acima de 600: corta no fim de frase
    words = " ".join(["palavra"] * 100)
    cut = rules._one_line(words)
    assert cut.endswith("palavra…") and len(cut) <= rules.QUOTE_MAX
    long_end = "Fim. " + "palavra " * 100
    assert rules._one_line(long_end).endswith("…")  # fim de frase cedo demais: corta na palavra
    assert rules._one_line("  curta   linha. ") == "curta linha."


def test_a53_long_record_cut_at_sentence_end() -> None:
    sentence = "O erro de exportação volta a ser tratado na sprint seguinte pela equipe de dados. "
    record = (sentence * 9)[:700]
    assert len(record) == 700
    quote = rules._one_line(record)
    assert len(quote) <= 600 and quote.endswith("dados.") and "…" not in quote


# Pares de csq-testes: a regra de 6 letras perdia plurais e verbos curtos.
@pytest.mark.parametrize("pair", [("custo", "custos"), ("verba", "verbas"), ("custa", "custam"),
                                  ("prazo", "prazos"), ("contrato", "contratos"), ("proposta", "propostas")])
def test_close_short_inflections(pair) -> None:
    left, right = pair
    assert rules._close(left, right) and rules._close(right, left)


@pytest.mark.parametrize("pair", [
    ("possa", "possibilidade"), ("virtude", "virtual"), ("corpo", "corporativa"), ("desejo", "desempenho"),
    ("realidade", "realocacao"), ("sentido", "sentenca"), ("politica", "policia"), ("comunicacao", "comunidade"),
    ("inflacao", "inflacionado"), ("custo", "custodia"),
])
def test_close_live_negatives(pair) -> None:
    left, right = pair
    assert not rules._close(left, right) and not rules._close(right, left)


def test_common_verbs_no_duplicates() -> None:
    import inspect

    block = inspect.getsource(rules).split("_COMMON_VERBS = frozenset(")[1].split(".split()")[0]
    words = block.strip().strip('("').split()
    assert len(words) == len(set(words))


AD = ("Com o Triplo Smart Mesh P 2.0 eu gerei um modelo pronto com topologia limpa em poucos minutos "
      "para os projetos e já levei direto para o Roblox Studio.")
ASKED = Record("minutes", "B", None, "Qual será o modelo de sustentação dos projetos concluídos e quando haverá uma "
               "equipe de serviços dedicada? 14:09", T0, raw="x")


@pytest.mark.parametrize("text", ["às 14:09", "(02:39)", "[00:06]"])
def test_numbers_skip_times(text) -> None:
    assert numbers(text) == frozenset()


def test_numbers_keep_real_values() -> None:
    assert numbers("R$ 1.500 e 2.5 milhões até 15/12") == {"1", "500", "2", "5", "15", "12"}
    assert numbers("verba de R$ 1.200.000 aprovada") == {"1", "200", "0"}


def test_fact_quote_fits_text_max() -> None:
    assert (rules.QUOTE_MAX, rules.TEXT_MAX, rules.ANSWER_MAX) == (600, 800, 320)
    for lang in UI_LANGUAGES:
        for key in ("advisor_fact_record", "advisor_recall_decision", "advisor_recall_minutes",
                    "advisor_recall_task", "advisor_recall_segment"):
            assert len(ui_message(lang, key).replace("{quote}", "")) + rules.QUOTE_MAX <= rules.TEXT_MAX, (lang, key)


# ------------------------------------------------------------------------- palavras que não nomeiam assunto


@pytest.mark.parametrize("lang", ["pt", "en", "es"])
def test_a6_filler_only_line_has_no_content(lang) -> None:
    assert content_words(FIXTURE["filler_rows"][lang]) == set()
    assert not content_words("alguém coisa parte questão dúvida assunto anything something cosa algo") & rules._FILLER


# ------------------------------------------------------------------------- <reunioes>: rank_meetings

X = Record("minutes", "X", None, "Bug na ferramenta de deploy corrigido na atualização de terça.", T0)
Y = Record("decision", "Y", None, "Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint 12.",
           T0, proximity=1)
Z = Record("segment", "Z", "z1", "A ferramenta de relatórios ficou lenta depois da atualização do banco.", T0)
WORKED_DF = {"ferramenta": 14, "atualizacao": 11, "voltou": 9, "relatorios": 2}


def test_rank_needs_a_rare_shared_word() -> None:
    """A palavra comum em todas as atas ("ferramenta") não prova o assunto; a rara ("relatorios") sim."""
    assert rank_meetings("Alguém mais viu bug na ferramenta?", [X, Y, Z], df=WORKED_DF, docs=40) == []
    line = "O bug na ferramenta de relatórios voltou depois da atualização?"
    assert rank_meetings(line, [X, Y, Z], df=WORKED_DF, docs=40) == [Z, Y]  # Z divide 3 palavras, Y 2


def test_rank_order_shared_then_proximity_then_feedback_then_date() -> None:
    later = T0.replace(month=12)
    a = Record("minutes", "A", None, "Contrato de suporte do fornecedor renovado", T0)
    b = Record("minutes", "B", None, "Contrato de suporte do fornecedor renovado ontem", T0, proximity=2)
    c = Record("minutes", "C", None, "Contrato de suporte do fornecedor renovado hoje", later, proximity=2)
    d = Record("minutes", "D", None, "Contrato de suporte do fornecedor renovado agora", T0, proximity=2, feedback=1)
    e = Record("minutes", "E", None, "Contrato de suporte do fornecedor renovado por dois anos com reajuste", T0)
    got = rank_meetings("o contrato de suporte do fornecedor foi renovado com reajuste?", [a, b, c, d, e])
    assert got == [e, d, c, b, a]


def test_rank_caps_and_skips_questions_and_short_speech() -> None:
    many = [Record("decision", f"S{i}", None, f"Orçamento da reforma aprovado na versão {i}", T0) for i in range(9)]
    asked = Record("minutes", "Q", None, "Qual o orçamento da reforma aprovado?", T0)
    short = Record("segment", "R", "r1", "orçamento da reforma", T0)
    got = rank_meetings("o orçamento da reforma", [asked, short, *many])
    assert len(got) == 6 and asked not in got and short not in got
    assert rank_meetings("", many) == [] and rank_meetings("tudo bem?", many) == []


def test_rank_finds_the_expected_record_of_the_recall_eval() -> None:
    """Os casos com resposta da avaliação de lembrança antiga: o registro esperado está entre os 6 enviados."""
    for case in (c for c in CASES if c["expect"]):
        got = rank_meetings(case["q"], _near(case.get("live", {})), df=DF, docs=DOCS)
        assert [case["expect"][0], case["expect"][1], case["expect"][2]] in [[r.kind, r.session_id, r.text] for r in got], case["name"]


def test_rank_skips_registry_names() -> None:
    names = ["Marina Prado"]
    assert "marina" not in content_words("o que a Marina decidiu sobre o prazo?", names)
    person = Record("minutes", "A", None, "Marina vai revisar o contrato", T0, raw="x")
    assert rank_meetings("o que a Marina Prado achou disso tudo?", [person], names) == []
