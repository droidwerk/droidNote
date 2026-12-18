"""Advisor 2.6.1 S6: o que o "Sim" e o "Não" ensinam, parte pura (A-41, A-43, A-44). Tudo inventado."""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.application import advisor_rules as rules
from app.domain.models import AdvisorComment

CASES = json.loads((Path(__file__).parent / "fixtures" / "advisor_feedback_eval.json").read_text("utf-8"))["cases"]
T0 = datetime(2026, 11, 1, 9, 0)
ANSWER = {"sim": True, "nao": False, None: None}


def _row(cid, kind, answer, cited, minute, *, quote=None, source_id=None) -> AdvisorComment:
    return AdvisorComment(
        id=cid, session_id="S-old", at_ms=minute * 60_000, kind=kind, text=f"texto {cid}", dedupe_key=f"{kind}:{cid}",
        origin="rule", created_at=T0 + timedelta(minutes=minute), source_session_id=cited,
        source_kind="minutes" if cited else None, source_id=source_id, quote=quote or (f"linha {cid}" if cited else None),
        relevant=ANSWER[answer],
    )


def _rows(case) -> list[AdvisorComment]:
    return [_row(*row) for row in case["rows"]]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_learned_table(case) -> None:
    got = rules.learned(_rows(case))
    want = case["expect"]
    assert [c.id for c in got.blocked] == want["blocked"]
    assert dict(got.conversations) == want["conversations"]
    assert got.left_out == frozenset(want["left_out"])
    assert dict(got.pace) == want["pace"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_a41_pure_and_order_free(case) -> None:
    rows = _rows(case)
    first = rules.learned(rows)
    assert rules.learned(rows) == first
    for seed in range(3):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        assert rules.learned(shuffled) == first
    assert rules.learned(tuple(rows)) == first


def test_fixture_covers_the_rows() -> None:
    names = {case["name"] for case in CASES}
    assert {"a43_two_no_no_yes", "a43_one_no_one_yes", "a43_three_yes", "a44_no3_yes1", "a44_no3_yes2",
            "a44_no2_yes0", "a44_21st_ignored", "empty"} <= names


def test_a44_caps_untouched() -> None:
    from app.application import advisor, advisor_web

    kind_max, cooldown = dict(rules.KIND_MAX), dict(rules.KIND_COOLDOWN_MS)
    for case in CASES:
        rules.learned(_rows(case))
    assert rules.KIND_MAX == kind_max and rules.KIND_COOLDOWN_MS == cooldown
    assert advisor.PARTNER_CALLS_MAX == 120 and advisor_web.ADVISOR_DAY_CALLS_MAX == 400
    assert not {"KIND_MAX", "calls", "max"} & set(rules.Learned.__dataclass_fields__)


def test_a44_pace_doubles_only_the_kind_cooldown() -> None:
    pace = rules.learned(_rows(next(c for c in CASES if c["name"] == "a44_no3_yes1"))).pace
    shown = _row("old", "suggestion", None, None, 0)
    shown = AdvisorComment(**{**shown.__dict__, "at_ms": 0})
    found = [rules.Candidate("suggestion", "suggestion:seg-9", {})]
    at = rules.KIND_COOLDOWN_MS["suggestion"]
    assert rules.pick(found, [shown], kinds={"suggestion"}, now_ms=at) is not None
    assert rules.pick(found, [shown], kinds={"suggestion"}, now_ms=at, pace=pace) is None
    assert rules.pick(found, [shown], kinds={"suggestion"}, now_ms=2 * at, pace=pace) is not None


def test_rows_cap_200() -> None:
    old_no = [_row("n1", "recall", "nao", "A", 0), _row("n2", "recall", "nao", "A", 1)]
    newer = [_row(f"y{i}", "suggestion", "sim", None, 10 + i) for i in range(rules.FEEDBACK_ROWS_MAX)]
    assert rules.learned(newer + old_no).left_out == frozenset()
    assert rules.learned(newer[1:] + old_no[1:] + old_no[:1]).blocked == (old_no[1],)


def test_n1_blocks_the_cited_record_and_2_6_0_cut_quote() -> None:
    record = rules.Record("minutes", "A", None, "Erro de exportação volta na sprint 12 do time", T0)
    other = rules.Record("minutes", "A", None, "Revisar o painel de vendas na sexta", T0)
    exact = rules.learned([_row("c1", "recall", "nao", "A", 1, quote=record.text)])
    assert exact.blocks(record) and not exact.blocks(other)
    cut = rules.learned([_row("c2", "recall", "nao", "A", 1, quote="Erro de exportação volta…")])
    assert cut.blocks(record) and not cut.blocks(other)
    yes = rules.learned([_row("c3", "recall", "sim", "A", 1, quote=record.text)])
    assert not yes.blocks(record)
    task = rules.Record("task", "A", "t-1", "Enviar o contrato revisado", T0)
    assert rules.learned([_row("c4", "fact", "nao", "A", 1, quote="outro texto", source_id="t-1")]).blocks(task)


def test_a43_feedback_enters_the_rank() -> None:
    text = "Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint 12."
    score = rules.learned([_row("c1", "recall", "nao", "A", 1), _row("c2", "recall", "sim", "A", 2)]).conversations
    assert score["A"] == -1
    base = rules.Record("decision", "B", None, text, T0, proximity=1)
    voted = rules.Record("decision", "A", None, text, T0, proximity=1, feedback=score["A"])
    assert rules.rank_meetings("o erro de exportação dos relatórios voltou?", [voted, base]) == [base, voted]


def test_new_kinds_citing_a_meeting_teach_like_recall() -> None:
    """Resposta, lembrança, correção e alerta que citam uma reunião anterior: o "Não" bloqueia o registro. Fonte
    documento ou web não ensina nada sobre outra reunião."""
    for kind in ("answer", "remind", "correct", "alert"):
        learned = rules.learned([_row("c1", kind, "nao", "A", 1)])
        assert learned.blocked and learned.conversations == {"A": -2}
    doc = AdvisorComment(id="d1", session_id="S", at_ms=0, kind="answer", text="t", dedupe_key="answer:x",
                         origin="rule", created_at=T0, source_kind="document", source_session_id="S",
                         source_id="doc-1", quote="trecho", relevant=False)
    assert rules.learned([doc]).blocked == () and rules.learned([doc]).conversations == {}


# ------------------------------------------------------------------------- o serviço usa o aprendido (A-42,
# A-48, A-50, B-38). Store real; modelo falso.


async def _voted_env(tmp_path, answer: bool = False):
    from app.domain.models import Session
    from app.infrastructure.persistence.sqlite import new_id
    from tests import test_advisor_service as svc

    store = svc.FeedbackSpyStore(tmp_path / "db.sqlite")
    await store.initialize()
    env = await svc._setup_recall(tmp_path, store=store)
    old = Session(id=new_id(), title="C", started_at=T0, ended_at=T0, status="stopped")
    await store.create_session(old)
    vote = AdvisorComment(id=new_id(), session_id=old.id, at_ms=0, kind="recall", text="Na reunião C: ...",
                          dedupe_key="recall:old", origin="rule", created_at=T0, source_kind="decision",
                          source_session_id=env.a.id, quote="Entrega da proposta ao cliente no dia 15")
    assert await store.add_advisor_comment(vote, source_text=svc.NOTES_A)
    assert await store.set_advisor_relevance(old.id, vote.id, answer)
    return env, old, svc


async def test_a42_no_blocks_the_record_in_a_later_recording(tmp_path) -> None:
    env, _old, svc = await _voted_env(tmp_path)
    assert await svc._fire(env, 16) is None
    for _ in range(3):
        env.clock.t += 10
        assert await env.service.tick() is None
    assert await env.store.list_advisor_history(env.b.id) == []
    [call] = env.service._llm.calls  # a pergunta foi ao modelo, mas sem o registro bloqueado
    assert "Entrega da proposta ao cliente no dia 15" not in call["prompt"]


async def test_a42_yes_keeps_it(tmp_path) -> None:
    env, _old, svc = await _voted_env(tmp_path, answer=True)
    comment = await svc._fire(env, 16)
    assert comment is not None and comment.kind == "answer" and comment.source_session_id == env.a.id


async def test_b38_a48_reset_during_recording(tmp_path) -> None:
    env, _old, svc = await _voted_env(tmp_path)
    assert await svc._fire(env, 16) is None
    reads = env.store.feedback_reads
    assert await env.store.clear_advisor_feedback() == 1
    env.service.feedback_changed()  # a rota chama antes de responder
    await svc._say_again(env)  # a mesma pergunta, dita de novo depois do reset
    await env.service.tick()  # a fala nova acerta o relógio; a pergunta espera 15 s
    env.clock.t += 16
    comment = await env.service.tick()
    assert env.store.feedback_reads == reads + 1
    assert env.service._learned == rules.learned([]), env.service._last
    assert comment is not None and comment.kind == "answer", env.service._last


@pytest.mark.parametrize("deleted", ["answered_in", "cited"])
async def test_a50_deleting_a_meeting_removes_its_effect(tmp_path, deleted) -> None:
    env, old, svc = await _voted_env(tmp_path)
    await svc._fire(env, 16)
    assert env.service._learned.blocked
    await env.store.delete_session(old.id if deleted == "answered_in" else env.a.id)
    env.service.feedback_changed()
    env.clock.t += 10
    await env.service.tick()
    assert await env.store.list_advisor_feedback() == [] and env.service._learned == rules.learned([])


async def test_v2_pace_reaches_pick(tmp_path, monkeypatch) -> None:
    from tests import test_advisor_service as svc

    env = await svc._setup(tmp_path)
    seen = []
    real = rules.pick

    def spy(*args, **kw):
        seen.append(kw.get("pace"))
        return real(*args, **kw)

    monkeypatch.setattr(rules, "pick", spy)
    env.service._feedback_stale = False
    env.service._learned = rules.Learned(pace={"answer": 2})
    await svc._fire(env, 45)
    assert seen and all(p == {"answer": 2} for p in seen)


# ------------------------------------------------------------------------- store real


@pytest.mark.parametrize("edited", ["base", "other"])
async def test_b36_editing_the_base_line_drops_the_vote(tmp_path, edited) -> None:
    from dataclasses import replace

    from app.domain.models import Session, TranscriptSegment
    from app.infrastructure.persistence.sqlite import SqliteStore, new_id
    from tests import test_advisor_outside as out

    store = SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    a = Session(id=new_id(), title="A", started_at=T0, ended_at=T0, status="stopped")
    await store.create_session(a)
    lines = []
    for i in range(3):
        base = TranscriptSegment(id=new_id(), session_id=a.id, start_ms=i * 600_000, end_ms=i * 600_000 + 5000,
                                 text=f"O lote {i} de etiquetas pode atrasar", source="loopback")
        other = replace(base, id=new_id(), start_ms=base.end_ms, end_ms=base.end_ms + 5000,
                        text=f"Seguimos com a pauta {i}")
        for segment in (base, other):
            await store.add_segment(segment)
        lines.append(base if edited == "base" else other)
        row = AdvisorComment(id=new_id(), session_id=a.id, at_ms=base.end_ms, kind="suggestion",
                             text=f"Confirme o lote {i} com o fornecedor hoje.", dedupe_key=f"suggestion:{base.id}",
                             origin="rule", created_at=T0 + timedelta(minutes=10 * i), worded=True,
                             seek_ms=base.start_ms)
        assert await store.add_advisor_comment(row)
        assert await store.set_advisor_relevance(a.id, row.id, False)
    env = await out._setup(tmp_path, store=store)  # gravação B
    await env.service._read_feedback()
    assert env.service._learned.pace == {"suggestion": 2}
    for segment in lines:
        await store.save_segment(replace(segment, text="Outro texto dito no lugar"))
    env.service.feedback_changed()
    await env.service._read_feedback()
    if edited == "base":
        assert await store.list_advisor_comments(a.id) == [] and await store.list_advisor_feedback() == []
        assert env.service._learned == rules.learned([])
    else:
        assert len(await store.list_advisor_feedback()) == 3 and env.service._learned.pace == {"suggestion": 2}
