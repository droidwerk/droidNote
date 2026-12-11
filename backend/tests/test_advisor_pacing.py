"""Advisor 2.6.1 V6: a gravação inteira com todas as regras ligadas (ai.md A-29, A-30, A-49, A-59, A-9 f;
backend.md B-16, B-28, B-40). Store real, modelo falso, nenhuma rede. Tudo inventado."""

from __future__ import annotations

import itertools
import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from app.application import advisor_recall
from app.application import advisor_rules as rules
from app.application.advisor import (
    ADVISOR_CHECK_SYSTEM,
    CHECK_CALLS_MAX,
    MODEL_CALLS_MAX,
    comment_out,
)
from app.application.export import advisor_markdown
from app.domain.models import Session, Summary, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id
from app.schemas.api import AdvisorStatusOut
from tests import test_advisor_outside as out
from tests import test_advisor_service as svc

SY = ["ba", "be", "bi", "bo", "bu", "da", "de", "di", "do", "du", "fa", "fe", "fi", "fo", "fu", "la", "le", "li", "lo", "lu", "ma", "me", "mi", "mo", "mu", "na", "ne", "ni", "no", "nu", "pa", "pe", "pi", "po", "pu"]
SOURCES = 10
TICK_MS = 10_000
STREAM_TICKS = 360  # 60 minutos de transcrição, um tique a cada 10 s
PAUSES = (48, 108, 168, 228, 288)  # 5 pausas, 6 tiques cada
STATUS_KEYS = {"available", "web", "last", "counts", "caps"}


def _word(n: int) -> str:
    b = len(SY)
    return SY[n % b] + SY[(n // b) % b] + SY[(n // b // b) % b]


class StreamLlm:
    """Sempre responde: sim na checagem (menos o registro marcado ZZREFUSE), sugestão ancorada na última fala,
    resposta de fora."""

    provider = "openai"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def generate_json(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None) -> str:
        if system == ADVISOR_CHECK_SYSTEM:
            kind = "check"
            answer = ('{"escolha": 0, "motivo": "assunto_diferente"}' if "ZZREFUSE" in prompt
                      else '{"escolha": 1, "motivo": "mesmo_assunto"}')
        elif "<conversa>" in prompt:
            kind = "suggest"
            last = prompt.split("<conversa>\n")[1].split("\n</conversa>")[0].splitlines()[-1]
            last = last.split(": ", 1)[1]  # 2.7: a linha vem como "[-m:ss] [Pn]: fala"
            words = last.split()
            answer = json.dumps({"tipo": "sugestao", "categoria": "proximo_passo",
                                 "texto": "Vale fechar " + " ".join(words[1:]) + ".", "base": last})
        else:
            kind = "outside"
            answer = out.GOOD
        self.calls.append({"kind": kind, "prompt": prompt, "system": system})
        return answer

    def seen(self, kind: str) -> int:
        return sum(call["kind"] == kind for call in self.calls)


async def _stream_env(tmp_path, monkeypatch, *, ask_every: int = 1):
    """`ask_every`: a pergunta (e a resposta de fora) só numa fala a cada tantas; 1 = toda fala (A-29)."""
    env = await out._setup(tmp_path, lines=())
    store = env.store
    await store.set_setting("advisor_kinds_off", '["talk_time"]')
    llm = StreamLlm()
    env.service._llm = env.llm = llm
    me = await store.create_person("Eu Mesmo")
    marina = await store.create_person("Marina Prado")
    await store.set_setting("self_person_id", me.id)
    await store.set_session_participants(env.session.id, [me.id, marina.id])
    past = datetime.now(tz=UTC) - timedelta(days=3)
    olds = []
    for j in range(SOURCES):
        old = Session(id=new_id(), title=f"ZZOLD{j}", started_at=past, ended_at=past, status="stopped")
        await store.create_session(old)
        await store.set_session_participants(old.id, [me.id, marina.id])
        notes = f"Notas da reunião {j}"
        await store.save_summary(Summary(id=new_id(), session_id=old.id, highlights=[], decisions=[], action_items=[],
                                         raw_text="", created_at=past, notes_markdown=notes))
        olds.append((old.id, notes))
    tasks = [TaskItem(id=f"T{i}", text=f"Enviar o contrato {_word(8000 + i)}", created_at=past) for i in range(3)]
    for task in tasks:
        await store.save_task(task)

    def record(n: int) -> rules.Record:
        """Um registro novo por fala (o mesmo registro não é citado duas vezes); o da conversa 0 é sempre o
        mesmo e a checagem o recusa."""
        source, notes = olds[n % SOURCES]
        text = "Decisão ZZREFUSE da reunião" if n % SOURCES == 0 else f"Decisão {_word(9000 + n)} da reunião"
        return rules.Record("decision", source, None, text, past, proximity=2, raw=notes)

    def candidates(inp):
        """Toda regra dispara em todo tique (A-29): a pergunta e a lembrança na penúltima fala, o fato na última."""
        found = [rules.Candidate("time", "time:10", {"minutes": 5, "count": 0})]
        found += [rules.Candidate("task", f"task:{t.id}", {"text": t.text}, source=t.text) for t in tasks]
        if len(inp.segments) >= 2:
            a, b = inp.segments[-2], inp.segments[-1]
            k = len(inp.segments) // 2
            ra, rb = record(k), record(k + 5)
            found += [
                rules.Candidate("fact", f"fact:{b.id}", {"quote": rb.text}, b.start_ms, rb.raw, rb, options=(rb,)),
                rules.Candidate("recall", f"recall:{a.id}", {"quote": ra.text}, a.start_ms, ra.raw, ra,
                                options=(ra,)),
            ]
            if k % ask_every == 0:
                found += [
                    rules.Candidate("outside", f"outside:{a.id}", {}, a.start_ms, ask=a.text),
                    rules.Candidate("question", f"question:{a.id}", {"quote": a.text}, a.start_ms, a.text),
                ]
        return found

    monkeypatch.setattr(rules, "candidates", candidates)
    env.people = (me, marina)
    return env


async def _run(env, *, pauses=()):
    """60 minutos de transcrição; em cada pausa o relógio da transcrição para (6 tiques parados)."""
    t_ms, k, paused_left, seen = 0, 0, 0, []
    status_before = None
    for tick in range(STREAM_TICKS + 6 * len(pauses)):
        if tick in pauses:
            status_before = await env.service.status()
            env.capture.state.paused, paused_left = True, 6
        if paused_left:
            await env.service.tick()
            assert (await env.service.status())["last"] == status_before["last"]
            paused_left -= 1
            if not paused_left:
                env.capture.state.paused = False
                resumed = await env.service.status()
                assert resumed["last"] == status_before["last"] and resumed["counts"] == status_before["counts"]
                seen.append((resumed, env.service._suggest_shown_ms))
            env.clock.t += TICK_MS / 1000
            continue
        t_ms += TICK_MS
        if tick % 3 == 0:
            for text in (f"quando fica pronto o {_word(6 * k)} do {_word(6 * k + 1)}",
                         f"o {_word(6 * k + 2)} do {_word(6 * k + 3)} com {_word(6 * k + 4)} e {_word(6 * k + 5)}"):
                await env.store.add_segment(TranscriptSegment(
                    id=new_id(), session_id=env.session.id, start_ms=t_ms - 4000, end_ms=t_ms, text=text,
                    speaker_cluster="v1", source="loopback"))
            k += 1
        await env.service.tick()
        env.clock.t += TICK_MS / 1000
    return seen


def _assert_pacing(rows) -> None:
    kinds = [c.kind for c in rows]
    assert len(rows) <= 37
    for kind, cap in {"time": 1, "task": 2, "fact": 3, "outside": 5, "suggestion": 20}.items():  # 2.7: 3 min
        assert kinds.count(kind) <= cap, kind
    assert kinds.count("recall") > 6  # recall e question não têm conta própria
    timed = sorted(c.at_ms for c in rows if c.kind != "time")
    assert all(b - a >= rules.MIN_GAP_MS for a, b in itertools.pairwise(timed))
    assert all(timed[i + 3] - timed[i] >= rules.BURST_WINDOW_MS for i in range(len(timed) - 3))
    shown = sorted(c.at_ms for c in rows if c.kind == "suggestion")
    assert all(b - a >= rules.SUGGEST_COOLDOWN_MS for a, b in itertools.pairwise(shown))
    per_source: dict[str, int] = {}
    for c in rows:
        if c.source_session_id:
            per_source[c.source_session_id] = per_source.get(c.source_session_id, 0) + 1
    assert per_source and max(per_source.values()) <= 2  # o terceiro comentário da mesma conversa não sai


def _assert_calls(env) -> None:
    llm = env.llm
    assert llm.seen("check") <= CHECK_CALLS_MAX and llm.seen("suggest") <= rules.SUGGEST_CALLS_MAX
    assert llm.seen("outside") <= MODEL_CALLS_MAX
    assert min(llm.seen("check"), llm.seen("outside"), llm.seen("suggest")) > 0


async def _assert_counts(env) -> None:
    counts = (await env.service.status())["counts"]  # B-28
    assert (counts["check"], counts["suggest"], counts["outside"]) == (
        env.llm.seen("check"), env.llm.seen("suggest"), env.llm.seen("outside"))
    assert counts["day"] == len(env.llm.calls)


def _assert_once_per_prompt(env, *, refused: bool = False) -> None:
    """A fala mandada à checagem e o registro recusado estão em um prompt só (B-40). 2.7: com a sugestão a cada
    3 min o registro recusado pode nem chegar à vez; `refused` exige que chegue (cadência da 2.6)."""
    lines = [c["prompt"].split("<fala>\n")[1].split("\n</fala>")[0] for c in env.llm.calls if c["kind"] == "check"]
    assert len(lines) == len(set(lines))
    seen = sum("ZZREFUSE" in c["prompt"] for c in env.llm.calls)
    assert seen == 1 if refused else seen <= 1


async def test_a29_a30_b28_sixty_minutes(tmp_path, monkeypatch) -> None:
    env = await _stream_env(tmp_path, monkeypatch)
    await _run(env)
    rows = await env.store.list_advisor_history(env.session.id)
    _assert_pacing(rows)
    # V6b: teto de custo atingido, a espécie sai e não segura as outras; o status diz por quê uma vez.
    capped = max(c.at_ms for c in rows if c.kind == "outside")
    assert env.llm.seen("outside") == MODEL_CALLS_MAX
    after = {c.kind for c in rows if c.at_ms > capped}
    assert {"suggestion", "task", "recall", "question"} <= after
    assert sum(c.kind == "question" for c in rows) > 2  # sem conta própria
    codes = [e["status"]["last"]["code"] for e in svc._events(env.queue, status=True) if e["status"]["last"]]
    assert codes.count("capped:calls") == 1 and env.service._aside == {"outside"}
    _assert_calls(env)
    await _assert_counts(env)
    _assert_once_per_prompt(env)


async def test_a59_b40_five_pauses(tmp_path, monkeypatch) -> None:
    # Cadência da 2.6 (5 e 10 min): sobra vez ao registro recusado, que tem de passar pela checagem uma vez só.
    monkeypatch.setattr(rules, "SUGGEST_EVERY_MS", 300_000)
    monkeypatch.setattr(rules, "SUGGEST_COOLDOWN_MS", 600_000)
    env = await _stream_env(tmp_path, monkeypatch, ask_every=8)  # todo tique tem candidato; sobra vez à sugestão
    resumed = await _run(env, pauses=PAUSES)
    status, _shown = resumed[-1]
    assert len(resumed) == 5 and status["counts"]["check"] > 0 and status["last"] is not None
    assert any(shown is not None for _status, shown in resumed)  # "last shown" sobrevive à pausa
    _assert_pacing(await env.store.list_advisor_history(env.session.id))
    _assert_calls(env)
    await _assert_counts(env)
    _assert_once_per_prompt(env, refused=True)
    # Um id novo zera os sete itens da gravação.
    other = Session(id=new_id(), title="Nova", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                    capture_mode="meeting", language="pt")
    await env.store.create_session(other)
    env.capture.state.session_id = other.id
    await env.service.tick()
    s = env.service
    assert (s._check_calls, s._suggest_calls, s._checked, s._refused, s._per_source, s._suggest_shown_ms,
            s._suggest_tried_ms, s._last, s._aside) == (0, 0, set(), set(), {}, None, None, None, set())


async def test_b16_status_events_of_the_run(tmp_path, monkeypatch) -> None:
    env = await _stream_env(tmp_path, monkeypatch, ask_every=8)  # perguntas espaçadas: sobra vez para a sugestão
    await _run(env)
    events = svc._events(env.queue, status=True)
    rows = await env.store.list_advisor_comments(env.session.id)
    assert {"recall", "outside", "suggestion"} <= {c.kind for c in rows}
    hello = AdvisorStatusOut.model_validate(await env.service.status()).model_dump()
    assert events and all(set(e["status"]) == STATUS_KEYS for e in events) and set(hello) == STATUS_KEYS
    dumped = json.dumps([e["status"] for e in events] + [hello], ensure_ascii=False)
    banned = [c.text for c in rows] + [s.text for s in await env.store.list_segments(env.session.id)]
    banned += ["http", "ZZ-TITLE-MARK", "ZZOLD", "Marina", "Prado", "Eu Mesmo", "participant", "overlap", "people"]
    banned += [p.id for p in env.people]
    assert not [word for word in banned if word in dumped]


# ------------------------------------------------------------------------- A-9 (f), A-49: o recall de verdade


@pytest.mark.parametrize("signal", [True, False])
async def test_a9f_a49_no_person_in_anything_of_the_run(tmp_path, monkeypatch, caplog, signal) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(advisor_recall, "RECALL_PEOPLE_SIGNAL", signal)
    env = await svc._setup_recall(tmp_path)
    store = env.store
    me = await store.create_person("Eu Mesmo")
    ana = await store.create_person("Ana Lima")
    bia = await store.create_person("Bia Souza")
    await store.set_setting("self_person_id", me.id)
    for session in (env.a, env.b):
        await store.set_session_participants(session.id, [me.id, ana.id, bia.id])
    comment = await svc._fire(env, 15)
    assert comment is not None and comment.kind == "recall" and env.llm.calls
    rows = await store.list_advisor_comments(env.b.id)
    with sqlite3.connect(store._path) as db:
        stored = json.dumps(db.execute("SELECT * FROM advisor_comments").fetchall(), ensure_ascii=False)
        columns = [row[1] for row in db.execute("PRAGMA table_info(advisor_comments)")]
    logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("droidnote"))
    prompts = " ".join(c["prompt"] + (c["system"] or "") for c in env.llm.calls)
    status = json.dumps(await env.service.status(), ensure_ascii=False)
    hello = json.dumps([comment_out(c) for c in rows], ensure_ascii=False, default=str)
    export = advisor_markdown(rows, "pt")
    everything = f"{stored} {logs} {prompts} {status} {hello} {export}"
    for banned in (me.id, ana.id, bia.id, "Eu Mesmo", "Ana Lima", "Bia Souza", "Lima", "Souza", "overlap"):
        assert banned not in everything, banned
    assert not [c for c in columns if any(w in c for w in ("person", "speaker", "voice", "cluster", "name"))]
