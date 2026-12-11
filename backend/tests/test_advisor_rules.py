"""Conselheiro S2, regras puras (spec docs/specs/advisor.md: C14 a C19). Falas inventadas."""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application import advisor_rules as rules
from app.application.advisor_rules import Candidate, RuleInput, candidates, pick, pick_asked, render
from app.core.i18n import UI_LANGUAGES
from app.domain.models import AdvisorComment, TaskItem, TranscriptSegment

FIXTURE = Path(__file__).parent / "fixtures" / "advisor_eval.json"
NOW = datetime.now(tz=UTC)
MIN = 60_000


def _mine(segment: TranscriptSegment) -> bool:
    return segment.source == "mic"


def _seg(i: int, text: str, start_ms: int, end_ms: int, cluster: str | None = "v1", source: str = "loopback"):
    return TranscriptSegment(id=f"s{i}", session_id="S", start_ms=start_ms, end_ms=end_ms, text=text,
                             speaker_cluster=cluster, source=source)


def _inp(segments, now_ms, *, pending=(), minutes_left=None, asked=False, can_tell_user=True) -> RuleInput:
    return RuleInput(segments=segments, now_ms=now_ms, mine=_mine, can_tell_user=can_tell_user,
                     pending=pending, minutes_left=minutes_left, asked=asked)


def _kinds(found) -> list[str]:
    return [c.kind for c in found]


# ------------------------------------------------------------------------- C14

CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


def test_c14_fixture_size() -> None:
    assert len(CASES) >= 12


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_c14_question_eval(case) -> None:
    segments = [_seg(i, t, int(a * 1000), int(b * 1000), v, src) for i, (t, a, b, v, src) in enumerate(case["lines"])]
    found = [c for c in candidates(_inp(segments, case["now_s"] * 1000)) if c.kind == "question"]
    assert bool(found) is case["fires"]
    if found:
        assert found[0].key.startswith("question:") and found[0].seek_ms is not None


# ------------------------------------------------------------------------- C15

TASK = TaskItem(id="T1", text="Enviar o contrato assinado ao jurídico", created_at=NOW)


def test_c15_task() -> None:
    talk = [_seg(0, "Bom dia a todos, vamos começar pela agenda", 0, 5000)]
    assert "task" not in _kinds(candidates(_inp(talk, 14 * MIN, pending=[TASK])))
    found = [c for c in candidates(_inp(talk, 15 * MIN, pending=[TASK])) if c.kind == "task"]
    assert found and found[0].key == "task:T1" and found[0].params["text"] == TASK.text
    said = talk + [_seg(1, "Falta o contrato ainda", 6000, 8000)]
    assert "task" not in _kinds(candidates(_inp(said, 15 * MIN, pending=[TASK])))
    empty = TaskItem(id="T2", text="Ver isso com ele", created_at=NOW)
    assert "task" not in _kinds(candidates(_inp(talk, 15 * MIN, pending=[empty])))
    assert "task" in _kinds(candidates(_inp(talk, 1 * MIN, pending=[TASK], asked=True)))


# ------------------------------------------------------------------------- C16


def test_c16_time() -> None:
    for left in (None, 0, -1, 10.5):
        assert "time" not in _kinds(candidates(_inp([], MIN, minutes_left=left)))
    for left in (10, 0.5):
        found = [c for c in candidates(_inp([], MIN, minutes_left=left)) if c.kind == "time"]
        assert found and found[0].key == "time:10"
    two = [TASK, TaskItem(id="T3", text="Revisar orçamento trimestral", created_at=NOW)]
    found = [c for c in candidates(_inp([], MIN, pending=two, minutes_left=10)) if c.kind == "time"]
    assert render(found[0], "pt") == "Faltam 10 min para o fim marcado. Tarefas anteriores ainda não citadas: 2."
    assert render(Candidate("time", "time:10", {"minutes": 3, "count": 0}), "pt") == "Faltam 3 min para o fim marcado."


# ------------------------------------------------------------------------- C17


def _talk_segments(span_ms: int, other_words: str | None = None):
    segs = [_seg(0, "Então eu queria explicar o plano todo", 0, 60_000, None, "mic")]
    if other_words:
        segs.append(_seg(1, other_words, 61_000, 62_000, "v2"))
    segs.append(_seg(2, "e seguindo com o resto do plano aqui", 63_000, span_ms, None, "mic"))
    return segs


def test_c17_talk_time() -> None:
    segs = _talk_segments(4 * MIN, "Sim, claro")
    assert "talk_time" in _kinds(candidates(_inp(segs, 4 * MIN + 5000)))
    assert "talk_time" not in _kinds(candidates(_inp(_talk_segments(4 * MIN - 1000), 4 * MIN)))
    assert "talk_time" not in _kinds(candidates(_inp(_talk_segments(4 * MIN, "Sim, claro, entendi"), 4 * MIN + 5000)))
    assert "talk_time" not in _kinds(candidates(_inp(segs, 4 * MIN + 5000, can_tell_user=False)))
    assert "talk_time" not in _kinds(candidates(_inp(segs, 4 * MIN + 21_000)))


# ------------------------------------------------------------------------- C18


def _row(kind: str, key: str, at_ms: int, origin: str = "rule") -> AdvisorComment:
    return AdvisorComment(id=key, session_id="S", at_ms=at_ms, kind=kind, text="x", dedupe_key=key,
                          origin=origin, created_at=NOW)


ALL = rules.KINDS


def test_c18_pick() -> None:
    q = Candidate("question", "question:a", {"quote": "x"})
    t = Candidate("time", "time:10", {"minutes": 9, "count": 0})
    now = 60 * MIN
    assert pick([q], [_row("question", "question:a", 0)], kinds=ALL, now_ms=now) is None
    many = [_row("time", f"k{i}", 0) for i in range(10)]
    assert pick([q], many, kinds=ALL, now_ms=now) == q  # 2.6.1 S4: sem teto total
    asked = [_row("question", f"a{i}", now - 1000, "asked") for i in range(6)]
    assert pick([q], asked, kinds=ALL, now_ms=now) == q  # pedido não conta para espaço nem rajada
    assert pick([t], [_row("task", "task:x", now - 179_000)], kinds=ALL, now_ms=now) is None
    assert pick([t], [_row("task", "task:x", now - 180_000)], kinds=ALL, now_ms=now) == t
    tasks = [_row("task", "task:1", 0), _row("task", "task:2", 0)]
    third = Candidate("task", "task:3", {"text": "x"})
    assert pick([third], tasks, kinds=ALL, now_ms=now) is None
    last_q = [_row("question", "question:old", now - 299_000)]
    assert pick([q, t], last_q, kinds=ALL, now_ms=now) == t
    assert pick([q], last_q, kinds=ALL, now_ms=now) is None
    assert pick([t], [], kinds=("question",), now_ms=now) is None
    talk = Candidate("talk_time", "talk:a", {"minutes": 4})
    task = Candidate("task", "task:9", {"text": "x"})
    assert pick([talk, task, q, t], [], kinds=ALL, now_ms=now) == t
    assert pick([talk, task, q], [], kinds=ALL, now_ms=now) == q
    assert pick([talk, task], [], kinds=ALL, now_ms=now) == task


# ------------------------------------------------------------------------- C56 (S4), advisor 2.6.1 S4


def test_c56_pick_answer_kinds() -> None:
    now = 60 * MIN
    recall = Candidate("recall", "recall:q", {"quote": "x"})
    task = Candidate("task", "task:9", {"text": "x"})
    assert pick([recall], [_row("task", "task:1", now - 30_000)], kinds=ALL, now_ms=now) == recall
    assert pick([task], [_row("recall", "recall:r", now - 30_000)], kinds=ALL, now_ms=now) == task
    t = Candidate("time", "time:10", {"minutes": 9, "count": 0})
    assert pick([t], [_row("recall", "recall:r", now - 10_000)], kinds=ALL, now_ms=now) == t  # EOG: só aviso segura
    assert pick([t], [_row("question", "question:r", now - 10_000)], kinds=ALL, now_ms=now) is None
    assert pick([recall], [_row("recall", "recall:r", now - 119_000)], kinds=ALL, now_ms=now) is None
    assert pick([recall], [_row("recall", "recall:r", now - 120_000)], kinds=ALL, now_ms=now) == recall
    for kind in ("question", "recall", "outside", "suggestion"):
        taken = [_row(kind, f"{kind}:Q", 0)]
        assert pick([Candidate(kind, f"{kind}:Q", {"quote": "x"})], taken, kinds=ALL, now_ms=now) is None
    facts = [_row("fact", f"fact:{i}", i * 200_000) for i in range(3)]
    assert pick([Candidate("fact", "fact:9", {"quote": "x"})], facts, kinds=ALL, now_ms=now) is None
    order = [Candidate(k, f"{k}:x", {"quote": "x", "minutes": 4, "text": "x", "count": 0})
             for k in reversed(rules.PRIORITY)]
    picked = []
    while (chosen := pick(order, [], kinds=ALL, now_ms=now)) is not None:
        picked.append(chosen.kind)
        order = [c for c in order if c is not chosen]
    assert picked == ["time", "fact", "recall", "outside", "question", "suggestion", "task", "talk_time"]


def test_c56_hidden_row_still_counts() -> None:
    # Linha cuja origem está na lixeira: list_advisor_comments esconde (C53), o histórico não. pick usa o histórico.
    now = 60 * MIN
    hidden = [_row("recall", "recall:Q", 0)]
    again = Candidate("recall", "recall:Q", {"quote": "x"})
    task = Candidate("task", "task:9", {"text": "x"})
    assert pick([again, task], hidden, kinds=ALL, now_ms=now) == task
    fresh = [_row("recall", "recall:Q", now - 10_000)]  # escondida, mas conta para o espaço mínimo
    assert pick([Candidate("recall", "recall:R", {"quote": "x"})], fresh, kinds=ALL, now_ms=now) is None


def test_s4_spacing_burst_and_pace() -> None:
    now = 60 * MIN
    recall = Candidate("recall", "recall:n", {"quote": "x"})
    t = Candidate("time", "time:10", {"minutes": 9, "count": 0})
    assert pick([recall], [_row("outside", "outside:a", now - 29_999)], kinds=ALL, now_ms=now) is None
    assert pick([recall], [_row("outside", "outside:a", now - 30_000)], kinds=ALL, now_ms=now) == recall
    late = [_row("outside", "outside:a", now - 190_000), _row("fact", "fact:b", now - 200_000),
            _row("recall", "recall:c", now - 290_000)]
    assert pick([recall], late, kinds=ALL, now_ms=now) is None  # rajada: 3 em 5 minutos
    assert pick([t], late, kinds=ALL, now_ms=now) == t  # time fica fora da rajada
    three = [_row("outside", "outside:a", now - 100_000), _row("fact", "fact:b", now - 200_000),
             _row("suggestion", "suggestion:c", now - 299_999)]
    assert pick([recall], three, kinds=ALL, now_ms=now) is None
    three[2] = _row("suggestion", "suggestion:c", now - 300_000)
    assert pick([recall], three, kinds=ALL, now_ms=now) == recall
    no = [_row("recall", "recall:r", now - 130_000)]
    assert pick([recall], no, kinds=ALL, now_ms=now) == recall
    assert pick([recall], no, kinds=ALL, now_ms=now, pace={"recall": 2}) is None
    facts = [_row("fact", f"fact:{i}", i * 200_000) for i in range(3)]
    assert pick([Candidate("fact", "fact:9", {"quote": "x"})], facts, kinds=ALL, now_ms=now, pace={"fact": 1}) is None
    assert rules.KIND_MAX == {"time": 1, "task": 2, "talk_time": 2, "fact": 3}


def test_a29_sixty_minutes_every_rule_fires() -> None:
    history: list[AdvisorComment] = []
    for now in range(0, 60 * MIN, 5000):
        found = [Candidate(kind, f"{kind}:{now}", {"quote": "x", "minutes": 4, "text": "x", "count": 0})
                 for kind in rules.PRIORITY if kind != "time"] + [Candidate("time", "time:10", {"minutes": 9})]
        chosen = pick(found, history, kinds=ALL, now_ms=now)
        if chosen is not None:
            history.append(_row(chosen.kind, chosen.key, now))
    count = {kind: sum(c.kind == kind for c in history) for kind in rules.PRIORITY}
    assert len(history) <= 37
    assert count["time"] == 1 and count["task"] <= 2 and count["fact"] <= 3 and count["talk_time"] <= 2
    assert count["suggestion"] <= 6 and count["recall"] > 6  # recall e question sem conta própria
    ats = sorted(c.at_ms for c in history if c.kind != "time")
    assert all(b - a >= rules.MIN_GAP_MS for a, b in itertools.pairwise(ats))
    assert all(ats[i + 3] - ats[i] >= rules.BURST_WINDOW_MS for i in range(len(ats) - 3))


def test_b26_no_total_cap_in_advisor_code() -> None:
    import inspect
    import re
    import subprocess
    import sys

    app = Path(__file__).parents[1] / "app" / "application"
    for name in ("advisor.py", "advisor_rules.py"):
        assert not re.search(r"advisor_max|max_total", (app / name).read_text(encoding="utf-8")), name
    assert "max_total" not in inspect.signature(pick).parameters
    done = subprocess.run([sys.executable, "-c", "import app.main"], cwd=Path(__file__).parents[1], timeout=120,
                          capture_output=True, check=False)
    assert done.returncode == 0


def test_pick_asked_no_cap_three_max() -> None:
    found = [Candidate("talk_time", "talk:a", {"minutes": 4}), Candidate("task", "task:9", {"text": "x"}),
             Candidate("question", "question:a", {"quote": "x"}), Candidate("time", "time:10", {"minutes": 9})]
    history = [_row("time", f"k{i}", 0) for i in range(10)]
    assert [c.kind for c in pick_asked(found, history, kinds=ALL)] == ["time", "question", "task"]
    assert pick_asked(found, [_row("time", "time:10", 0)], kinds=("time",)) == []


# ------------------------------------------------------------------------- C19

SAMPLES = [
    Candidate("question", "question:a", {"quote": "E quem valida o schema do pedido antes disso?"}),
    Candidate("task", "task:a", {"text": "Enviar o contrato assinado ao jurídico"}),
    Candidate("time", "time:10", {"minutes": 10, "count": 0}),
    Candidate("time", "time:10", {"minutes": 10, "count": 2}),
    Candidate("talk_time", "talk:a", {"minutes": 4}),
]


@pytest.mark.parametrize("locale", sorted(UI_LANGUAGES))
def test_c19_render_every_language(locale) -> None:
    for candidate in SAMPLES:
        text = render(candidate, locale)
        assert text and len(text) <= rules.TEXT_MAX and "{" not in text


def test_c19_clip_and_braces_and_no_names() -> None:
    long = Candidate("question", "question:a", {"quote": "palavra " * 120})
    assert len(render(long, "pt")) <= rules.TEXT_MAX == 800
    assert render(Candidate("question", "question:a", {"quote": "valor {x} aqui?"}), "pt")
    # Falantes com nome ("Marina Prado" é a pessoa p1): o texto não cita ninguém.
    question = [TranscriptSegment(id="q", session_id="S", start_ms=0, end_ms=5000, speaker_id="p1",
                                  text="E quem valida o schema do pedido antes disso?", source="loopback")]
    talk = [TranscriptSegment(id="u1", session_id="S", start_ms=6000, end_ms=60_000, text="Eu explico o plano todo",
                              source="mic"),
            TranscriptSegment(id="u2", session_id="S", start_ms=61_000, end_ms=5 * MIN, text="e sigo explicando",
                              source="mic")]
    found = candidates(_inp(question, 50_000)) + candidates(_inp(talk, 5 * MIN + 5000, minutes_left=5))
    assert {"question", "time", "talk_time"} <= set(_kinds(found))
    for candidate in found:
        assert "Marina" not in render(candidate, "pt") and "Prado" not in render(candidate, "pt")


# ------------------------------------------------------------------------- S5: regra outside (C62, C63)

OUTSIDE_Q = "O Arquivo Norte permite um índice maior que 1 GB?"


def _outside_inp(segments, *, path="local", can_tell_user=True, names=()) -> RuleInput:
    return RuleInput(segments=segments, now_ms=60_000, mine=_mine, can_tell_user=can_tell_user, pending=(),
                     minutes_left=None, names=names, lang="pt", outside_path=path)


def test_s5_outside_rule() -> None:
    other = [_seg(1, OUTSIDE_Q, 5_000, 10_000)]
    found = candidates(_outside_inp(other))
    assert _kinds(found) == ["outside", "question"]
    assert (found[0].key, found[1].key) == ("outside:s1", "question:s1")  # 2.6.1 S5.1: chaves separadas
    assert found[0].ask == OUTSIDE_Q and found[0].seek_ms == 5_000 and found[0].params == {}
    assert _kinds(candidates(_outside_inp(other, path=None))) == ["question"]
    assert _kinds(candidates(_outside_inp(other, can_tell_user=False))) == ["question"]
    own = [_seg(1, OUTSIDE_Q, 5_000, 10_000, cluster="v9", source="mic")]
    assert _kinds(candidates(_outside_inp(own))) == ["outside"]  # a própria pergunta: só a resposta de fora
    inside = [_seg(1, "Quando nossos clientes migram para o plano novo?", 5_000, 10_000)]
    assert _kinds(candidates(_outside_inp(inside))) == ["question"]  # o portão recusa: fica o modelo fixo
    named = [_seg(1, "A Marina já aprovou o orçamento do plano?", 5_000, 10_000)]
    assert _kinds(candidates(_outside_inp(named, names=["Marina Prado"]))) == ["question"]
    answered = other + [_seg(2, "Permite sim, até dois gigas", 12_000, 15_000, cluster="v2")]
    assert candidates(_outside_inp(answered)) == []


# ------------------------------------------------------------------------- advisor 2.6.1, S1 (A-1)


@pytest.mark.parametrize(
    ("provider", "has_key", "accepted", "code"),
    [
        ("neste_pc", True, True, "needs_openai"),
        ("neste_pc", False, False, "needs_openai"),
        ("ollama", True, True, "needs_openai"),
        ("", True, True, "needs_openai"),
        ("openai", False, True, "needs_key"),
        ("openai", False, False, "needs_key"),
        ("openai", True, False, "needs_notice"),
        ("openai", True, True, "ok"),
    ],
)
def test_a1_availability(provider, has_key, accepted, code) -> None:
    assert rules.availability(provider=provider, has_key=has_key, accepted=accepted) == code


# ------------------------------------------------------------------------- advisor 2.6.1, S7 (A-52, A-53)


def test_a52_a53_answer_whole_or_refused() -> None:
    words = ("A documentação informa que o limite permanece em cem requisições simultâneas por minuto por projeto, "
             "ampliável mediante solicitação formal ao suporte especializado.")
    assert len(words.split()) == 22 and 160 <= len(words) <= rules.ANSWER_MAX
    raw = json.dumps({"geral": True, "sei": True, "resposta": words})
    assert rules.safe_answer_why(raw, locale="pt", names=()) == (words, "")
    endless = " ".join(["palavra"] * 113)[:900]
    assert len(endless) == 900
    raw = json.dumps({"geral": True, "sei": True, "resposta": endless})
    assert rules.safe_answer_why(raw, locale="pt", names=()) == (None, "clean")


# ------------------------------------------------------------------------- advisor 2.6.1, S5.1 e S2 (A-34, A-14, B-7)


def test_a34_question_and_outside_of_one_line_block_each_other() -> None:
    q = Candidate("question", "question:s1", {"quote": "x"})
    out = Candidate("outside", "outside:s1", {}, ask="x")
    other = Candidate("question", "question:s2", {"quote": "x"})
    assert pick_asked([q, other], [_row("outside", "outside:s1", 0)], kinds=ALL) == [other]
    assert pick_asked([out], [_row("question", "question:s1", 0)], kinds=ALL) == []
    assert pick_asked([out], [_row("recall", "recall:s1", 0)], kinds=ALL) == [out]  # a lembrança não bloqueia
    assert pick_asked([q], [_row("recall", "recall:s1", 0)], kinds=ALL) == []  # mas segura o aviso fixo


Y = rules.Record("decision", "A", None, "Ferramenta de relatórios: o erro de exportação volta na sprint 12.", NOW,
                 raw="x")


def _cited(kind: str, key: str, record: rules.Record, quote: str) -> AdvisorComment:
    return AdvisorComment(id=key, session_id="S", at_ms=0, kind=kind, text="x", dedupe_key=key, origin="rule",
                          created_at=NOW, source_kind=record.kind, source_session_id=record.session_id,
                          source_id=record.source_id, quote=quote)


def test_a14_record_cited_once_per_recording() -> None:
    quote = rules._one_line(Y.text)
    first = Candidate("recall", "recall:q1", {"quote": quote}, 0, record=Y)
    second = Candidate("recall", "recall:q2", {"quote": quote}, 0, record=Y)
    fact = Candidate("fact", "fact:q3", {"quote": quote}, 0, record=Y)
    assert pick_asked([first], [], kinds=ALL) == [first]
    shown = [_cited("recall", "recall:q1", Y, quote)]
    assert pick_asked([second, fact], shown, kinds=ALL) == []
    other = rules.Record("decision", "A", None, "Contrato de suporte renovado por dois anos com o fornecedor.", NOW)
    third = Candidate("recall", "recall:q4", {"quote": other.text}, 0, record=other)
    assert pick_asked([third], shown, kinds=ALL) == [third]


def test_b1_record_key() -> None:
    long = "Ferramenta de relatórios com erro de exportação " + "palavra " * 110  # 900 caracteres
    assert len(long.strip()) >= 900
    rec = rules.Record("minutes", "A", None, long, NOW)
    quote = rules._one_line(rec.text)
    key = rules.record_key(rec.session_id, rec.source_id, quote)
    stored = _cited("recall", "recall:q1", rec, quote)
    assert rules.record_key(stored.source_session_id, stored.source_id, stored.quote) == key
    assert rules._cites(stored, key)
    for kind, sid in (("task", "T1"), ("segment", "G1")):
        assert rules.record_key("A", sid, "um texto") == rules.record_key("A", sid, "outro texto") == ("A", sid)
    old = _cited("recall", "question:q0", rules.Record("minutes", "B", None, "x", NOW),
                 "Erro de exportação volta na sprint…")  # citação cortada pela 2.6.0
    same = rules.record_key("B", None, "Erro de exportação volta na sprint 12 com prioridade alta")
    other = rules.record_key("B", None, "Contrato de suporte renovado por dois anos")
    partial = rules.record_key("B", None, "Erro de exportação volta na sprintar")
    assert rules._cites(old, same) and not rules._cites(old, other) and not rules._cites(old, partial)
    assert not rules._cites(old, rules.record_key("C", None, "Erro de exportação volta na sprint 12"))


# ------------------------------------------------------------------------- advisor 2.7: pergunta para quem usa o app

TESSA = rules.self_tokens("Raul Tessa")
ASKED = "Acho que vocês ainda usam esse Nimbo Flow, né, Atessa? Não sei se o Atessa conhece isso."


def _addressed(rows, now_ms=60_000):
    segments = [_seg(i, text, start, start + 3000, source=source) for i, (text, start, source) in enumerate(rows)]
    return rules.addressed_to_user(segments, _mine, TESSA, now_ms)


def test_addressed_fuzzy_atessa_matches_tessa() -> None:
    assert _addressed([(ASKED, 40_000, "loopback")]).id == "s0"
    assert _addressed([("Tesa, pode mandar o relatório amanhã", 40_000, "loopback")]) is None  # 4 letras: não
    assert _addressed([("Tesse, pode mandar o relatório amanhã", 40_000, "loopback")]).id == "s0"  # 1 letra
    assert _addressed([("A Atessa abriu a reunião de hoje.", 40_000, "loopback")]) is None  # sem pergunta
    assert _addressed([(ASKED, 40_000, "loopback")], now_ms=40_000 + 3000 + 120_001) is None  # mais de 2 min


def test_addressed_voce_question() -> None:
    assert _addressed([("E você, consegue mandar a planilha hoje", 40_000, "loopback")]).id == "s0"
    assert _addressed([("Vocês mandam a planilha hoje?", 40_000, "loopback")]) is None  # o grupo
    assert _addressed([("O que vocês acham do prazo da entrega?", 40_000, "loopback")]) is None


def test_addressed_cleared_after_user_speaks_8_words() -> None:
    rows = [(ASKED, 30_000, "loopback"), ("Sim, é isso mesmo, tem essa função", 40_000, "mic")]
    assert _addressed(rows).id == "s0"  # 7 palavras: ainda não respondeu
    rows.append(("Lá no portal.", 50_000, "mic"))
    assert _addressed(rows) is None


def test_addressed_ignores_user_own_lines() -> None:
    assert _addressed([("Tessa, você pode ver isso aqui?", 40_000, "mic")]) is None


def test_tag_question_ta_bom_not_question() -> None:
    line = "Tá, gente, eu mandei um e-mail com a planilha para todos ontem, tá bom?"
    assert rules.untag(line) == "Tá, gente, eu mandei um e-mail com a planilha para todos ontem"
    assert not rules._is_question(line)
    inp = _inp([_seg(0, line, 0, 3000)], 60_000)
    assert [c for c in candidates(inp) if c.kind == "question"] == []
    assert _addressed([(line, 40_000, "loopback")]) is None
    assert rules._is_question("Quem fecha a pauta da sexta-feira? Tá bom?")


@pytest.mark.parametrize(("text", "group"), [
    ("Definam quem fecha a pauta da sexta.", True),
    ("Confirmem o prazo do lote com o fornecedor.", True),
    ("Alinhem a lista de grupos antes da migração.", True),
    ("Diga: eu fecho a pauta até sexta.", False),
    ("Pergunte quem fecha a pauta da sexta.", False),
    ("Também vale conferir o prazo do lote.", False),
    ("Mensagem do fornecedor ainda não chegou, confirme.", False),
])
def test_group_imperative_dropped(text, group) -> None:
    assert rules.group_order(text) is group
    raw = json.dumps({"tipo": "sugestao", "categoria": "proximo_passo", "texto": text,
                      "base": "quem fecha a pauta da sexta"})
    _got, code = rules.read_suggestion(raw, ["e quem fecha a pauta da sexta afinal"], [], "pt", [])
    assert (code == "suggest:group") is group


def test_addressed_full_name_of_another_person_does_not_call_user() -> None:
    segments = [_seg(0, "Marina Tessa, pode revisar o contrato?", 40_000, 43_000, source="loopback")]
    assert rules.addressed_to_user(segments, _mine, TESSA, 60_000, ["Marina Tessa"]) is None
    assert rules.addressed_to_user(segments, _mine, TESSA, 60_000).id == "s0"  # sem cadastro: como antes


# Teste ao vivo 2.7, com falas e nomes inventados (nada da chamada real).
OTHERS = ["Carla Mota - Orion", "Renato - Orion", "Marina Tessa", "Raul Ramos", "Sofia Reis", "Poliana Dias"]


def _to_user(text: str, others=OTHERS):
    segments = [_seg(0, text, 40_000, 43_000, source="loopback")]
    return rules.addressed_to_user(segments, _mine, TESSA, 60_000, others)


def test_addressed_misheard_name_next_to_common_word() -> None:
    line = "Acho que vocês já usam esse painel de custos, né, Atessa? Não sei se o Atessa sabe disso, dessa ou daquela."
    assert _to_user(line).id == "s0"


@pytest.mark.parametrize("text", [
    "Carla Mota, você pode mandar o número?",  # nome cadastrado inteiro + vírgula no começo
    "Carla, você consegue?",  # primeiro nome + vírgula no começo
    "Você consegue, Rê?",  # começo do primeiro nome, com maiúscula, no último trecho antes do "?"
    "E você, consegue ver isso amanhã, Carla?",
    "Você pode mandar, Carla? Eu espero aqui.",  # o "?" final da fala é o último "?"
])
def test_addressed_voce_to_someone_else(text) -> None:
    assert _to_user(text) is None


@pytest.mark.parametrize("text", [
    "Como a Carla disse, você pode mandar o número?",  # nome no meio
    "Carla disse que você pode mandar o número?",  # nome como sujeito, sem vírgula
    "Renato falou que você ia mandar, consegue?",
    "Mota comentou que você tem o número, pode mandar?",  # sobrenome não é candidato
    "Orion pediu que você mande o contrato, consegue?",  # empresa não é candidata
    "Você consegue mandar isso, pô?",  # minúscula: não vale como começo de "Poliana"
    "Você pode mandar, só?",  # minúscula: não vale como começo de "Sofia"
    "Você pode mandar o número, Tessa?",  # o nome de quem usa o app
    "Você usa o fluxo de aprovação, SharePoint?",  # maiúscula que não é nome do cadastro
    "Você pode mandar, Carla Mota?",  # dois tokens no fim: regra (b) pede um só
    "Você já falou com o Renato sobre isso?",
    "E você, consegue mandar a planilha hoje",
    "Você pode ver isso, né?",
    "Raul, você pode revisar o contrato?",  # "Raul" de "Raul Ramos" é também de quem usa o app
])
def test_addressed_voce_still_to_user(text) -> None:
    assert _to_user(text).id == "s0"


@pytest.mark.parametrize("text", [
    "Essa equipe nova, a gente consegue criar um grupo maior?",  # "essa" dentro de "tessa"
    "Nessa parte a gente consegue fechar hoje?",
    "Quem cuida dessa parte do contrato?",
])
def test_addressed_common_word_is_not_the_misheard_name(text) -> None:
    assert _to_user(text) is None


# Teste ao vivo 2.7, rodada 4: vocativo no meio da fala; pergunta já respondida por outra voz.
@pytest.mark.parametrize("text", [
    "O Renato falou de um grupo, Renato, que a gente criou ontem... Você lembra qual que é esse grupo? É um só?",
    "Sobre o painel de custos, Sofia, você consegue mandar o link hoje?",
])
def test_addressed_mid_line_vocative_is_someone_else(text) -> None:
    assert _to_user(text) is None


def _turns(*rows, now_ms):
    segments = [_seg(i, text, start, start + 3000, cluster=voice, source="mic" if voice == "me" else "loopback")
                for i, (text, start, voice) in enumerate(rows)]
    return rules.addressed_to_user(segments, _mine, TESSA, now_ms, OTHERS)


def test_addressed_dropped_after_another_voice_answers() -> None:
    ask = ("Tessa, você sabe qual é o prazo do lote?", 40_000, "v1")
    assert _turns(ask, now_ms=70_000).id == "s0"
    assert _turns(ask, ("É sexta, eu vi no portal.", 52_000, "v2"), now_ms=70_000) is None  # t+12 s; card em t+30 s
    assert _turns(ask, ("Ah, sim.", 52_000, "v2"), now_ms=70_000).id == "s0"  # 2 palavras: não respondeu
    assert _turns(ask, ("Porque o fornecedor ainda não confirmou nada.", 52_000, "v1"), now_ms=70_000).id == "s0"
    assert _turns(ask, ("É sexta, eu vi no portal.", 52_000, None), now_ms=70_000).id == "s0"  # voz desconhecida


def test_addressed_dropped_when_asker_moves_on() -> None:
    ask = ("Tessa, você sabe qual é o prazo do lote?", 40_000, "v1")
    assert _turns(ask, ("Carla, você tem o número do contrato?", 50_000, "v1"), now_ms=70_000) is None
    assert _turns(ask, ("E vocês, o que acham do prazo?", 50_000, "v1"), now_ms=70_000) is None
    assert _turns(ask, ("Tem o número aí?", 50_000, "v1"), now_ms=70_000).id == "s0"  # seguimento, ainda para Tessa


def test_addressed_kept_when_asker_follows_up_after_short_reply() -> None:
    # Achado csq-testes rodada 4: a continuação de quem perguntou não conta como resposta de outra voz.
    ask = ("Tessa, você sabe qual é o prazo do lote?", 40_000, "v1")
    rows = (ask, ("Não sei não", 50_000, "v2"), ("Tem o número aí?", 53_000, "v1"))
    assert _turns(*rows, now_ms=70_000).id == "s0"
    # Nome do cadastro só citado (não vocativo) na pergunta seguinte não tira a pergunta do usuário.
    assert _turns(ask, ("O Renato já mandou o contrato?", 50_000, "v1"), now_ms=70_000).id == "s0"
