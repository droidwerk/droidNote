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
    assert advisor.MODEL_CALLS_MAX == 5 and advisor_web.ADVISOR_DAY_CALLS_MAX == 150 and rules.SUGGEST_CALLS_MAX == 12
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


def test_a43_feedback_enters_the_score() -> None:
    text = "Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint 12."
    score = rules.learned([_row("c1", "recall", "nao", "A", 1), _row("c2", "recall", "sim", "A", 2)]).conversations
    base = rules.Record("decision", "A", None, text, T0, proximity=1)
    voted = rules.Record("decision", "A", None, text, T0, proximity=1, feedback=score["A"])
    assert rules._score(2, 1, voted) == rules._score(2, 1, base) - 1
