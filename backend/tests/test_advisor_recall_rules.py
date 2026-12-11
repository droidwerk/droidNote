"""Conselheiro S4, regras puras de recall e fact (spec docs/specs/advisor.md: C49, C50, C51). Tudo inventado."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from app.application import advisor_rules as rules
from app.application import sessions
from app.application.advisor_rules import (
    Record,
    RuleInput,
    candidates,
    content_words,
    fact_for,
    minutes_records,
    numbers,
    recall_for,
    record_lang,
    render,
)
from app.application.brief import TITLE_MATCH, title_similarity
from app.application.task_autodone import _words
from app.core.i18n import UI_LANGUAGES, ui_message
from app.domain.models import TranscriptSegment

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


def _seg(text: str, *, sid: str = "q1", end_s: float = 10, lang: str | None = "pt", source: str = "loopback"):
    return TranscriptSegment(id=sid, session_id="NOW", start_ms=int(end_s * 1000) - 3000, end_ms=int(end_s * 1000),
                             text=text, speaker_cluster="v1", source=source, language=lang)


def _inp(segments, now_s: float, *, records=None, asked=False, names=(), lang="pt", mine=lambda s: False):
    return RuleInput(segments=segments, now_ms=int(now_s * 1000), mine=mine, can_tell_user=True, pending=(),
                     minutes_left=None, asked=asked, records=records or {s.id: RECORDS for s in segments},
                     names=names, lang=lang)


def _found(kind: str, inp: RuleInput):
    return [c for c in candidates(inp) if c.kind == kind]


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


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_c49_recall_eval(case) -> None:
    inp = _inp([_seg(case["q"], lang=case["lang"])], 25, records={"q1": _near(case.get("live", {}))})
    found = _found("recall", dataclasses.replace(inp, df=DF, docs=DOCS))
    if case["expect"] is None:
        assert found == []
        return
    assert len(found) == 1
    record = found[0].record
    assert [record.kind, record.session_id, record.text] == case["expect"]
    assert found[0].key == "recall:q1" and found[0].source == record.raw


def test_c49_timing_asked_and_own_question() -> None:
    q = "A entrega da proposta ao cliente ficou para qual dia?"
    assert _found("recall", _inp([_seg(q)], 19)) == []  # 9 s
    assert len(_found("recall", _inp([_seg(q)], 20))) == 1  # 10 s
    assert _found("recall", _inp([_seg(q)], 191)) == []  # 181 s
    assert len(_found("recall", _inp([_seg(q)], 10, asked=True))) == 1
    mine = _inp([_seg(q, source="mic")], 25, mine=lambda s: s.source == "mic")
    assert [c.key for c in _found("recall", mine)] == ["recall:q1"]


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


def test_c50_fact_fires_and_renders() -> None:
    found = _found("fact", _inp([_seg(LINE)], 25, records={"q1": [DECISION]}))
    assert len(found) == 1 and found[0].key == "fact:q1"
    assert render(found[0], "pt") == "Sobre esse número, o registro de outra reunião diz: “Entrega da proposta ao cliente no dia 15”"


@pytest.mark.parametrize(("line", "record", "now_s", "lang"), [
    ("a entrega da proposta ao cliente ficou para o dia 15 então", DECISION, 25, "pt"),  # número em comum
    ("a entrega da proposta ao cliente ficou para semana que vem", DECISION, 25, "pt"),  # sem número
    (LINE, Record("decision", "A", None, "Entrega da proposta ao cliente na sexta", T0, raw="x"), 25, "pt"),
    ("a entrega da proposta ficou para o dia 20 de novo", DECISION, 25, "pt"),  # 2 palavras em comum
    ("a entrega da proposta ao cliente ficou para o dia 20?", DECISION, 25, "pt"),
    ("entrega proposta cliente dia 20", DECISION, 25, "pt"),  # 5 palavras
    (LINE, Record("segment", "A", "g", "Entrega da proposta ao cliente no dia 15 combinado", T0, raw="x"), 25, "pt"),
    (LINE, DECISION, 19, "pt"),  # menos de 10 s
    (LINE, DECISION, 25, "de"),  # idioma fora
])
def test_c50_fact_silent(line, record, now_s, lang) -> None:
    assert _found("fact", _inp([_seg(line, lang=lang)], now_s, records={"q1": [record]})) == []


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


def test_c50_no_speaker_name() -> None:
    names = ["Marina Prado"]
    seg = TranscriptSegment(id="q1", session_id="NOW", start_ms=0, end_ms=10_000, text=LINE, speaker_id="p-marina",
                            language="pt")
    for found in (_found("fact", _inp([seg], 25, records={"q1": [DECISION]}, names=names)),
                  _found("recall", _inp([_seg("A entrega da proposta ao cliente ficou para qual dia?")], 25,
                                        names=names))):
        assert found and not re.search("marina|prado", render(found[0], "pt"), re.IGNORECASE)


# ------------------------------------------------------------------------- C51


def test_c51_no_search_by_person() -> None:
    names = ["Marina Prado"]
    assert "marina" not in content_words("o que a Marina decidiu sobre o prazo?", names)
    person = Record("minutes", "A", None, "Marina vai revisar o contrato", T0, raw="x")
    assert recall_for("o que a Marina Prado achou disso tudo?", [person], names) == []
    prazo = Record("decision", "A", None, "Prazo da proposta decidido: dia 15", T0, raw="x", proximity=2)
    assert recall_for("o que a Marina decidiu sobre o prazo da proposta?", [prazo], names)[:1] == [prazo]


# ------------------------------------------------------------------------- falas inventadas (caso do teste ao vivo de 2026-12-04)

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


# Cada pergunta casava pela regra antiga (4 primeiras letras, verbos comuns): "possa" com "possibilidade",
# "corpo" com "corporativa", "virtude" com "virtual". Melhor perder que citar reunião sem relação.
@pytest.mark.parametrize("question", [
    "que possa passar pela nossa cabeça?",
    "A virtude depende da consciência de cada um?",
    "O corpo e a mente são a mesma coisa?",
    "O desejo é a essência do ser humano?",
    "O tempo da realidade é uma ilusão?",
    "Existe sentido na natureza das coisas?",
])
def test_recall_live_false_positive(question) -> None:
    assert recall_for(question, BUSINESS) == []
    assert _found("recall", _inp([_seg(question)], 25, records={"q1": BUSINESS})) == []


def test_recall_inflection_still_matches() -> None:
    plural = Record("decision", "A", None, "Contratos de suporte renovados por dois anos", T0, raw="x")
    assert recall_for("Os contrato de suporte foi renovado por quanto tempo?", [plural])[:1] == [plural]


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
    found = _found("recall", _inp([_seg("Vamos criar um portal único de fornecedores para reunir os pedidos?")], 25,
                                  records={"q1": BUSINESS}))
    assert found and found[0].params["quote"] == quote


# Advisor 2.6.1 S7: texto inteiro (A-51, A-53 parte pura).
LONG_RECORD = ("Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint seguinte, com prioridade "
               "alta e dono definido pela equipe de dados, depois da revisão do contrato de suporte do fornecedor, "
               "da conferência dos arquivos gerados na última semana, das planilhas antigas, da nova rotina de testes automáticos para cada exportação e da conversa "
               "com o time financeiro sobre o fechamento mensal dos números consolidados do trimestre corrente")


def test_a51_recall_keeps_whole_quote() -> None:
    assert 440 <= len(LONG_RECORD) <= 460
    record = Record("decision", "A", None, LONG_RECORD, T0, raw=LONG_RECORD)
    found = _found("recall", _inp([_seg("O erro de exportação da ferramenta de relatórios volta na sprint?")], 25,
                                  records={"q1": [record]}))
    assert found
    quote, text = found[0].params["quote"], render(found[0], "pt")
    assert quote == LONG_RECORD and "…" not in quote and "…" not in text
    assert text.rstrip("”").endswith("corrente") and len(text) <= rules.TEXT_MAX


def test_a53_long_record_cut_at_sentence_end() -> None:
    sentence = "O erro de exportação volta a ser tratado na sprint seguinte pela equipe de dados. "
    record = (sentence * 9)[:700]
    assert len(record) == 700
    quote = rules._one_line(record)
    assert len(quote) <= 600 and quote.endswith("dados.") and "…" not in quote


def test_fact_for_skips_spoken_records() -> None:
    spoken = Record("segment", "A", "g", "Entrega da proposta ao cliente no dia 15", T0, raw="x")
    assert fact_for(LINE, [spoken]) == []
    assert fact_for(LINE, [DECISION])[:1] == [DECISION]


# ------------------------------------------------------------------ rodada 2 do teste ao vivo de 2026-12-04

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


def test_recall_short_plural_matches() -> None:
    record = Record("decision", "A", None, "Verbas e custos do projeto aprovados pela diretoria", T0, raw="x")
    assert recall_for("Qual foi a verba e o custo do projeto?", [record])[:1] == [record]


def test_common_verbs_no_duplicates() -> None:
    import inspect

    block = inspect.getsource(rules).split("_COMMON_VERBS = frozenset(")[1].split(".split()")[0]
    words = block.strip().strip('("').split()
    assert len(words) == len(set(words))


AD = ("Com o Triplo Smart Mesh P 2.0 eu gerei um modelo pronto com topologia limpa em poucos minutos "
      "para os projetos e já levei direto para o Roblox Studio.")
ASKED = Record("minutes", "B", None, "Qual será o modelo de sustentação dos projetos concluídos e quando haverá uma "
               "equipe de serviços dedicada? 14:09", T0, raw="x")


def test_fact_live_ad_is_silent() -> None:
    assert numbers(ASKED.text) == frozenset()  # "P 2.0" da fala continua número; o registro não tem nenhum
    assert fact_for(AD, [ASKED]) == []
    assert _found("fact", _inp([_seg(AD)], 25, records={"q1": [ASKED]})) == []
    # Controle: a mesma linha escrita como fato, com número, avisa; como pergunta (com hora no fim), não.
    said = "O modelo de sustentação dos projetos concluídos terá 40 pessoas"
    fact = Record("minutes", "B", None, "O modelo de sustentação dos projetos concluídos terá equipe em 2027", T0,
                  raw="x")
    assert fact_for(said, [fact])[:1] == [fact]
    asks = Record("minutes", "B", None, "Qual o modelo de sustentação dos projetos concluídos em 2027? 14:09", T0,
                  raw="x")
    assert fact_for(said, [asks]) == []
    assert recall_for("Qual o modelo de sustentação dos projetos concluídos?", [ASKED]) == []


@pytest.mark.parametrize("text", ["às 14:09", "(02:39)", "[00:06]"])
def test_numbers_skip_times(text) -> None:
    assert numbers(text) == frozenset()


def test_numbers_keep_real_values() -> None:
    assert numbers("R$ 1.500 e 2.5 milhões até 15/12") == {"1", "500", "2", "5", "15", "12"}
    assert numbers("verba de R$ 1.200.000 aprovada") == {"1", "200", "0"}


# Par de csq-testes: a regra de versão de 5433523 comia "1.200.000" e o fato sumia.
def test_fact_money_pair_fires() -> None:
    decision = Record("decision", "A", None, "O orçamento do projeto de migração foi aprovado em R$ 1.200.000", T0,
                      raw="x")
    said = "O orçamento do projeto de migração ficou em 900 mil reais"
    assert fact_for(said, [decision])[:1] == [decision]
    assert _found("fact", _inp([_seg(said)], 25, records={"q1": [decision]})) != []


def test_fact_quote_fits_text_max() -> None:
    assert (rules.QUOTE_MAX, rules.TEXT_MAX, rules.ANSWER_MAX) == (600, 800, 320)
    for lang in UI_LANGUAGES:
        for key in ("advisor_fact_record", "advisor_recall_decision", "advisor_recall_minutes",
                    "advisor_recall_task", "advisor_recall_segment"):
            assert len(ui_message(lang, key).replace("{quote}", "")) + rules.QUOTE_MAX <= rules.TEXT_MAX, (lang, key)


# ------------------------------------------------------------------------- advisor 2.6.1 S2, estágio 1 (A-6, A-7)


@pytest.mark.parametrize("lang", ["pt", "en", "es"])
def test_a6_filler_only_line_has_no_content(lang) -> None:
    assert content_words(FIXTURE["filler_rows"][lang]) == set()
    assert not content_words("alguém coisa parte questão dúvida assunto anything something cosa algo") & rules._FILLER


@pytest.mark.parametrize("lang", ["pt", "en", "es"])
def test_a7_closing_line_is_not_looked_up(lang) -> None:
    case = next(c for c in CASES if c["name"] == f"closing_line {lang}")
    assert len(content_words(case["q"])) < rules.RECALL_MIN_SPECIFIC
    assert recall_for(case["q"], RECORDS) == []
    assert _found("recall", _inp([_seg(case["q"], lang=lang)], 25, lang=lang)) == []


def test_a7_one_content_word_and_question_inside_segment() -> None:
    assert content_words("Alguém mais viu bug na ferramenta?") == {"ferramenta"}
    asked = Record("segment", "E", "g", "Contrato de suporte? Sim, renovado por dois anos com o fornecedor", T0, raw="x")
    assert recall_for("O contrato de suporte foi renovado com o fornecedor?", [asked]) == []
    plain = Record("segment", "E", "g", "Contrato de suporte renovado por dois anos com o fornecedor", T0, raw="x")
    assert recall_for("O contrato de suporte foi renovado com o fornecedor?", [plain])[:1] == [plain]


# ------------------------------------------------------------------------- advisor 2.6.1 S2, estágio 2 (A-8, A-17)

X = Record("minutes", "X", None, "Bug na ferramenta de deploy corrigido na atualização de terça.", T0)
Y = Record("decision", "Y", None, "Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint 12.",
           T0, proximity=1)
Z = Record("segment", "Z", "z1", "A ferramenta de relatórios ficou lenta depois da atualização do banco.", T0)
WORKED_DF = {"ferramenta": 14, "atualizacao": 11, "voltou": 9, "relatorios": 2}


def test_a8_worked_example() -> None:
    assert recall_for("Alguém mais viu bug na ferramenta?", [X, Y, Z], df=WORKED_DF, docs=40) == []
    line = "O bug na ferramenta de relatórios voltou depois da atualização?"
    assert recall_for(line, [X, Y, Z], df=WORKED_DF, docs=40) == [Y]
    inp = dataclasses.replace(_inp([_seg(line)], 25, records={"q1": [X, Y, Z]}), df=WORKED_DF, docs=40)
    [found] = _found("recall", inp)
    assert found.record is Y and found.options == (Y,)


def test_a8_top_three_at_most_two_per_meeting() -> None:
    def rec(session: str, i: int) -> Record:
        return Record("decision", session, None, f"Ferramenta de relatórios exporta planilha número {i} hoje", T0,
                      proximity=1)
    found = recall_for("A ferramenta de relatórios exporta a planilha?", [rec("A", 1), rec("A", 2), rec("A", 3),
                                                                           rec("B", 4)], df={}, docs=40)
    assert len(found) == rules.CHECK_TOP and [r.session_id for r in found].count("A") == 2


def test_a17_fact_needs_a_rare_word() -> None:
    record = Record("decision", "A", None, "Entrega da proposta ao cliente no dia 15", T0)
    common = {"entrega": 9, "proposta": 9, "cliente": 9}
    assert fact_for(LINE, [record], df=common, docs=40) == []
    assert fact_for(LINE, [record], df={**common, "proposta": 1}, docs=40) == [record]
