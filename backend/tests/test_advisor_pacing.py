"""A gravação inteira com o parceiro de reunião e os avisos fixos ligados: ritmo, tetos, pausas, status e nenhuma
pessoa em nada do que sai ou fica. Store real, modelo falso, nenhuma rede. Tudo inventado."""

from __future__ import annotations

import itertools
import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from app.application import advisor_recall
from app.application import advisor_rules as rules
from app.application.advisor import PARTNER_CALLS_MAX, comment_out
from app.application.export import advisor_markdown
from app.domain.models import ChatDocument, DocumentChunk, Session, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id
from app.schemas.api import AdvisorStatusOut
from tests import test_advisor_outside as out
from tests import test_advisor_service as svc

SY = ["ba", "be", "bi", "bo", "bu", "da", "de", "di", "do", "du", "fa", "fe", "fi", "fo", "fu", "la", "le", "li", "lo",
      "lu", "ma", "me", "mi", "mo", "mu", "na", "ne", "ni", "no", "nu", "pa", "pe", "pi", "po", "pu"]
TICK_MS = 10_000
STREAM_TICKS = 360  # 60 minutos de transcrição, um tique a cada 10 s
PAUSES = (48, 108, 168, 228, 288)  # 5 pausas, 6 tiques cada
STATUS_KEYS = {"available", "web", "last", "counts", "caps"}
GAP = {"correct": 60_000, "remind": 60_000, "alert": 240_000}


def _word(n: int) -> str:
    b = len(SY)
    return SY[n % b] + SY[(n // b) % b] + SY[(n // b // b) % b]


class StreamLlm:
    """Responde sempre com a ação que o gatilho permite e um dado novo (nunca repete a conversa)."""

    provider = "openai"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def generate_json(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None,
                            reasoning: str | None = None) -> str:
        trigger = prompt.split("<gatilho>\n")[1].split("\n")[0]
        n = len(self.calls)
        self.calls.append({"trigger": trigger, "prompt": prompt, "system": system})
        item = _word(50_000 + n)
        acao, texto, fontes = {
            "afirmacao": ("corrigir", f"O prazo registrado do item {item} é dia {n % 28 + 1}.", ["doc1"]),
            "pergunta_aberta": ("responder", f"O item {item} fica pronto em {n + 2} dias úteis.", ["conversa"]),
            "pergunta_para_voce": ("responder", f"O item {item} fica pronto em {n + 2} dias úteis.", ["conversa"]),
            "hesitacao": ("lembrar", f"O prazo registrado do item {item} é dia {n % 28 + 1}.", ["doc1"]),
        }.get(trigger, ("alertar", f"A decisão do item {item} ainda não tem responsável definido.", []))
        estado = {"assunto": f"Contrato {item}", "decisoes": [], "dados": [f"item {item} em {n} dias"], "abertas": []}
        return json.dumps({"acao": acao, "texto": texto, "fontes": fontes, "pesquisa": "", "estado": estado})

    def seen(self, trigger: str) -> int:
        return sum(call["trigger"] == trigger for call in self.calls)


async def _stream_env(tmp_path):
    env = await out._setup(tmp_path, lines=())
    store = env.store
    llm = StreamLlm()
    env.service._llm = env.llm = llm
    me = await store.create_person("Eu Mesmo")
    marina = await store.create_person("Marina Prado")
    await store.set_setting("self_person_id", me.id)
    await store.set_session_participants(env.session.id, [me.id, marina.id])
    doc = ChatDocument(id=new_id(), name="ZZDOC Contrato.docx", kind="docx", size=1, pages=1, chunks=1, chars=1,
                       created_at=datetime.now(tz=UTC), session_id=env.session.id)
    await store.save_document(doc, [DocumentChunk(doc.id, 0, "O contrato registra o prazo de cada item e lote.")])
    past = datetime.now(tz=UTC) - timedelta(days=3)
    tasks = [TaskItem(id=f"T{i}", text=f"Enviar o contrato {_word(8000 + i)}", created_at=past) for i in range(3)]
    for task in tasks:
        await store.save_task(task)
    env.service._brief = svc.FakeBrief(tasks)
    env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=50)
    env.people = (me, marina)
    return env


async def _run(env, *, pauses=()):
    """60 minutos de transcrição; em cada pausa o relógio da transcrição para (6 tiques parados)."""
    t_ms, k, paused_left, seen = 0, 0, 0, []
    status_before = None
    for tick in range(STREAM_TICKS + 6 * len(pauses)):
        if tick in pauses:
            status_before = await env.service.status()
            state_before = dict(env.service._state)
            env.capture.state.paused, paused_left = True, 6
        if paused_left:
            await env.service.tick()
            assert (await env.service.status())["last"] == status_before["last"]
            paused_left -= 1
            if not paused_left:
                env.capture.state.paused = False
                resumed = await env.service.status()
                assert resumed["last"] == status_before["last"] and resumed["counts"] == status_before["counts"]
                assert env.service._state == state_before  # a pausa não apaga o estado da reunião
                seen.append(resumed)
            env.clock.t += TICK_MS / 1000
            continue
        t_ms += TICK_MS
        if tick % 3 == 0:
            for text in (f"o contrato {_word(6 * k)} do lote {_word(6 * k + 1)} vence no dia {k % 28 + 1}",
                         f"quando fica pronto o contrato {_word(6 * k + 2)} do {_word(6 * k + 3)}?"):
                await env.store.add_segment(TranscriptSegment(
                    id=new_id(), session_id=env.session.id, start_ms=t_ms - 4000, end_ms=t_ms, text=text,
                    speaker_cluster="v1", source="loopback"))
            k += 1
        await env.service.tick()
        env.clock.t += TICK_MS / 1000
    return seen


def _assert_pacing(rows) -> None:
    kinds = [c.kind for c in rows]
    assert kinds.count("time") <= 1 and kinds.count("task") <= 2
    assert {"answer", "correct"} <= set(kinds)
    timed = sorted(c.at_ms for c in rows if c.kind != "time" and c.origin == "rule")
    assert all(b - a >= rules.MIN_GAP_MS for a, b in itertools.pairwise(timed))
    assert all(timed[i + 3] - timed[i] >= rules.BURST_WINDOW_MS for i in range(len(timed) - 3))
    for kind, gap in GAP.items():
        same = sorted(c.at_ms for c in rows if c.kind == kind)
        assert all(b - a >= gap for a, b in itertools.pairwise(same)), kind
    assert len({c.dedupe_key for c in rows}) == len(rows)


async def _assert_counts(env, ticks: int) -> None:
    counts = (await env.service.status())["counts"]
    assert counts["partner"] == len(env.llm.calls) <= min(PARTNER_CALLS_MAX, ticks)  # uma consulta por tique
    assert counts["day"] == len(env.llm.calls)


async def test_sixty_minutes(tmp_path) -> None:
    env = await _stream_env(tmp_path)
    await _run(env)
    rows = await env.store.list_advisor_history(env.session.id)
    _assert_pacing(rows)
    await _assert_counts(env, STREAM_TICKS)
    assert env.llm.seen("afirmacao") > 0 and env.llm.seen("pergunta_aberta") > 0
    for call in env.llm.calls:  # nada de pessoa ou documento pelo nome no que sai
        for banned in ("Marina", "Prado", "Eu Mesmo", "ZZDOC", "ZZ-TITLE-MARK"):
            assert banned not in call["prompt"], banned


async def test_five_pauses_and_a_new_recording(tmp_path) -> None:
    env = await _stream_env(tmp_path)
    resumed = await _run(env, pauses=PAUSES)
    assert len(resumed) == 5 and resumed[-1]["counts"]["partner"] > 0 and resumed[-1]["last"] is not None
    _assert_pacing(await env.store.list_advisor_history(env.session.id))
    await _assert_counts(env, STREAM_TICKS)
    other = Session(id=new_id(), title="Nova", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                    capture_mode="meeting", language="pt")
    await env.store.create_session(other)
    env.capture.state.session_id = other.id
    await env.service.tick()
    s = env.service
    assert (s._partner_calls, s._web_calls, s._partner_tried, s._state, s._sweep_ms, s._last, s._aside) == (
        0, 0, set(), {}, 0, None, set())


async def test_status_events_of_the_run(tmp_path) -> None:
    env = await _stream_env(tmp_path)
    await _run(env)
    events = svc._events(env.queue, status=True)
    rows = await env.store.list_advisor_comments(env.session.id)
    hello = AdvisorStatusOut.model_validate(await env.service.status()).model_dump()
    assert events and all(set(e["status"]) == STATUS_KEYS for e in events) and set(hello) == STATUS_KEYS
    dumped = json.dumps([e["status"] for e in events] + [hello], ensure_ascii=False)
    banned = [c.text for c in rows] + [s.text for s in await env.store.list_segments(env.session.id)]
    banned += ["http", "ZZ-TITLE-MARK", "ZZDOC", "Marina", "Prado", "Eu Mesmo", "Contrato ", "assunto"]
    banned += [p.id for p in env.people]
    assert not [word for word in banned if word in dumped]


# ------------------------------------------------------------------------- o recall de verdade: nenhuma pessoa


@pytest.mark.parametrize("signal", [True, False])
async def test_no_person_in_anything_of_the_run(tmp_path, monkeypatch, caplog, signal) -> None:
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
    comment = await svc._fire(env, 16)
    assert comment is not None and comment.kind == "answer" and env.llm.calls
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
    assert not re.search(r"ZZ-TITLE-A", prompts)  # título da outra reunião só na tela
