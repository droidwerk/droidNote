"""Conselheiro, serviço: modos, portões, tarefas abertas, avisos fixos, busca nas outras reuniões e status.
Captura, briefing e relógio falsos; modelo falso."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.application import advisor as advisor_module
from app.application.advisor import AdvisorService
from app.application.bus import EventBus
from app.application.capture import CaptureState
from app.domain.models import Session, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id
from tests.test_advisor_outside import FakeLlm

QUOTE = "E quem valida o schema do pedido antes disso?"


async def _openai(store) -> FakeLlm:
    """O Conselheiro só roda com OpenAI, chave e aviso aceito."""
    await store.set_setting("asr_api_key", "sk-test-invented")
    await store.set_setting("openai_disclaimer_accepted", "1")
    return FakeLlm(provider="openai")
APP = Path(__file__).resolve().parents[1] / "app" / "application"


class FakeCapture:
    def __init__(self, session_id: str) -> None:
        self.state = CaptureState(recording=True, session_id=session_id)
        self.busy = False
        self.planned_end: datetime | None = None

    def asr_busy(self) -> bool:
        return self.busy


class FakeBrief:
    def __init__(self, pending=(), fail: bool = False) -> None:
        self.pending = list(pending)
        self.fail = fail
        self.calls: list[str] = []

    async def for_session(self, session_id: str):
        self.calls.append(session_id)
        if self.fail:
            raise RuntimeError("schema do pedido")
        return SimpleNamespace(pending=self.pending)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class CountingStore(SqliteStore):
    segment_reads = 0

    async def list_segments(self, session_id):
        self.segment_reads += 1
        return await super().list_segments(session_id)


async def _setup(tmp_path, *, mode="auto", capture_mode="meeting", brief=None, lines=((QUOTE, 5000, 10000),)):
    store = CountingStore(tmp_path / "db.sqlite")
    await store.initialize()
    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title="Reunião", started_at=now, ended_at=None, status="recording",
                      capture_mode=capture_mode, language="pt")
    await store.create_session(session)
    for text, start, end in lines:
        await store.add_segment(TranscriptSegment(id=new_id(), session_id=session.id, start_ms=start, end_ms=end,
                                                  text=text, speaker_cluster="v1", source="loopback"))
    await store.set_setting("advisor_mode", mode)
    bus = EventBus()
    capture = FakeCapture(session.id)
    clock = Clock()
    llm = await _openai(store)
    service = AdvisorService(store, bus, capture, brief or FakeBrief(), ui_language=lambda: "pt", clock=clock,
                             llm=llm)
    queue = await bus.subscribe()
    return SimpleNamespace(store=store, bus=bus, capture=capture, clock=clock, service=service, queue=queue,
                           session=session, llm=llm)


async def _fire(env, seconds: float = 0) -> object:
    """Primeiro tique marca o relógio; o segundo, `seconds` depois, avalia."""
    await env.service.tick()
    env.clock.t += seconds
    return await env.service.tick()


def _events(queue, *, status: bool = False) -> list[dict]:
    """Eventos de comentário; `status=True`: só os de status (o tique publica um quando o status muda)."""
    out = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor" and ("status" in event) is status:
            out.append(event)
    return out


# ------------------------------------------------------------------------- C22


@pytest.mark.parametrize("mode", ["off", "ask"])
async def test_c22_off_and_ask_do_nothing(tmp_path, mode) -> None:
    env = await _setup(tmp_path, mode=mode)
    assert await _fire(env, 60) is None
    assert env.store.segment_reads == 0
    assert await env.store.list_advisor_comments(env.session.id) == []


# ------------------------------------------------------------------------- C23


def _ending(env) -> None:
    """Fim marcado daqui a 5 minutos: o aviso de tempo é o comentário fixo do tique."""
    env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=5)


async def test_c23_auto_stores_once_and_publishes(tmp_path) -> None:
    env = await _setup(tmp_path)
    await env.service.tick()
    _ending(env)
    comment = await env.service.tick()
    assert comment is not None and comment.kind == "time" and comment.origin == "rule"
    events = _events(env.queue)
    assert len(events) == 1 and events[0]["silent"] is False and events[0]["comment"]["id"] == comment.id
    assert "dedupe_key" not in events[0]["comment"]
    env.clock.t += 10
    assert await env.service.tick() is None
    assert len(await env.store.list_advisor_comments(env.session.id)) == 1


async def test_c23_quiet_is_silent(tmp_path) -> None:
    env = await _setup(tmp_path, mode="quiet")
    _ending(env)
    assert await env.service.tick() is not None
    assert _events(env.queue)[0]["silent"] is True


@pytest.mark.parametrize("block", ["paused", "lecture", "asr_busy", "stopped"])
async def test_c23_gates(tmp_path, block) -> None:
    env = await _setup(tmp_path, capture_mode="lecture" if block == "lecture" else "meeting")
    if block == "paused":
        env.capture.state.paused = True
    if block == "asr_busy":
        env.capture.busy = True
    if block == "stopped":
        env.capture.state.recording = False
    assert await _fire(env, 45) is None
    assert await env.store.list_advisor_comments(env.session.id) == []


# ------------------------------------------------------------------------- C24


def test_c24_no_emotion() -> None:
    # Da S5 em diante a parte da assinatura (sem `llm`) é trocada pelo C62 e C64 (spec, nota do C24).
    assert "llm" in inspect.signature(AdvisorService.__init__).parameters
    for name in ("advisor.py", "advisor_rules.py", "advisor_recall.py", "advisor_web.py"):
        source = (APP / name).read_text(encoding="utf-8")
        assert "app.infrastructure.llm" not in source
        assert not re.search(r"voices|rms|monitor|energy|emotion", source)


# ------------------------------------------------------------------------- C25


async def test_c25_no_text_in_logs_or_diagnostics(tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    env = await _setup(tmp_path)
    _ending(env)
    assert await env.service.tick() is not None
    # Só o logger "droidnote" tem handler (core/logging.py); o DEBUG do aiosqlite mostra os parâmetros do SQL
    # e não chega ao backend.log.
    records = [r for r in caplog.records if r.name.startswith("droidnote")]
    assert not any("schema do pedido" in r.getMessage() for r in records)
    assert any("kind=time" in r.getMessage() for r in records)
    assert not logging.getLogger("aiosqlite").handlers

    from app.application.diagnostics import write_diagnostic_zip

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "backend.log").write_text("\n".join(r.getMessage() for r in records), encoding="utf-8")
    fake = SimpleNamespace(data_dir=tmp_path, provider="ollama", whisper_model="small", ollama_model="x",
                           host="127.0.0.1")
    with zipfile.ZipFile(write_diagnostic_zip(fake)) as archive:
        assert set(archive.namelist()) <= {"summary.json", "backend.log", "boot-error.log"}
        for member in archive.namelist():
            assert "schema do pedido" not in archive.read(member).decode("utf-8", "replace")


async def test_c25_store_error_has_fixed_text(tmp_path) -> None:
    env = await _setup(tmp_path)
    from app.domain.models import AdvisorComment

    bad = AdvisorComment(id="x", session_id=env.session.id, at_ms=0, kind="mood", text="schema do pedido",
                         dedupe_key="mood:x", origin="rule", created_at=datetime.now(tz=UTC))
    with pytest.raises(ValueError) as err:
        await env.store.add_advisor_comment(bad)
    assert "schema do pedido" not in str(err.value)


# ------------------------------------------------------------------------- C26


async def test_c26_pending_loaded_once_per_session(tmp_path) -> None:
    brief = FakeBrief([TaskItem(id="T1", text="Enviar o contrato assinado ao jurídico", created_at=datetime.now(tz=UTC))])
    env = await _setup(tmp_path, brief=brief)
    for _ in range(3):
        await env.service.tick()
    assert brief.calls == [env.session.id]
    other = Session(id=new_id(), title="Outra", started_at=datetime.now(tz=UTC), ended_at=None, status="recording")
    await env.store.create_session(other)
    env.capture.state.session_id = other.id
    await env.service.tick()
    assert brief.calls == [env.session.id, other.id]


async def test_c26_pause_reloads_pending(tmp_path) -> None:
    brief = FakeBrief()
    env = await _setup(tmp_path, brief=brief)
    await env.service.tick()
    env.capture.state.paused = True
    await env.service.tick()
    env.capture.state.paused = False
    await env.service.tick()
    assert brief.calls == [env.session.id, env.session.id]


@pytest.mark.parametrize("change", ["edit", "delete", "done"])
async def test_c26_task_changed_after_enter_gives_no_row(tmp_path, change) -> None:


    env = await _setup(tmp_path, lines=())
    task = await env.store.save_task(TaskItem(id=new_id(), text="Enviar o contrato assinado ao jurídico",
                                              created_at=datetime.now(tz=UTC)))
    env.service._brief = FakeBrief([task])
    await env.service.tick()  # _enter guarda a lista
    if change == "edit":
        await env.store.save_task(replace(task, text="Enviar o contrato ao financeiro"))
    if change == "delete":
        await env.store.delete_task(task.id)
    if change == "done":
        await env.store.save_task(replace(task, done=True, done_at=datetime.now(tz=UTC)))
    env.clock.t += 16 * 60
    assert await env.service.tick() is None
    assert await env.store.list_advisor_comments(env.session.id) == []


async def test_c26_brief_failure_gives_no_task_comment(tmp_path) -> None:
    env = await _setup(tmp_path, brief=FakeBrief(fail=True), lines=())
    await env.service.tick()
    env.clock.t += 16 * 60
    assert await env.service.tick() is None


# ------------------------------------------------- check_now (pedido da pessoa)


async def test_check_now_task_at_minute_one_and_time(tmp_path) -> None:
    env = await _setup(tmp_path, mode="ask", lines=(("Bom dia, vamos começar a reunião", 0, 60_000),))
    task = TaskItem(id="T1", text="Enviar o contrato assinado ao jurídico", created_at=datetime.now(tz=UTC))
    env.service._brief = FakeBrief([await env.store.save_task(task)])
    env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=5)
    first = await env.service.check_now()
    assert [c.kind for c in first] == ["time", "task"] and {c.origin for c in first} == {"asked"}
    assert all(e["silent"] is True for e in _events(env.queue))
    assert await env.service.check_now() == []


async def test_check_now_skips_speech_kinds_while_asr_busy(tmp_path) -> None:
    env = await _setup(tmp_path, mode="ask")
    env.clock.t += 0
    await env.service.check_now()  # marca o relógio
    env.capture.busy = True
    env.clock.t += 45
    calls = len(env.llm.calls)
    assert await env.service.check_now() == [] and len(env.llm.calls) == calls  # sem consulta com ASR atrasado
    env.capture.busy = False
    await env.service.check_now()
    assert len(env.llm.calls) == calls + 1


async def test_run_survives_errors(tmp_path, monkeypatch) -> None:
    env = await _setup(tmp_path)
    calls = []

    async def boom():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("schema do pedido")
        raise asyncio.CancelledError

    monkeypatch.setattr(advisor_module, "ADVISOR_TICK_S", 0)
    monkeypatch.setattr(env.service, "tick", boom)
    with pytest.raises(asyncio.CancelledError):
        await env.service.run()
    assert len(calls) == 2


# ================================================================ C55: registros de outras reuniões no parceiro

from app.application.advisor_recall import AdvisorRecall
from app.domain.models import Summary

NOTES_A = "## Decisões\n- **Entrega da proposta ao cliente no dia 15**\n"
ASK = "A entrega da proposta ao cliente ficou para qual dia?"
TITLE_A = "ZZ-TITLE-A Kickoff"
CITED = json.dumps({"acao": "responder", "texto": "A entrega ficou para o dia 15, decidido antes.",
                    "fontes": ["reuniao1"], "pesquisa": "", "estado": {}})


class SpyRecall(AdvisorRecall):
    def __init__(self, store, *, fail: bool = False) -> None:
        super().__init__(store)
        self.calls: list[str] = []
        self.fail = fail

    async def records_for(self, text, sources, *, names):
        self.calls.append(text)
        if self.fail:
            raise RuntimeError(ASK)
        return await super().records_for(text, sources, names=names)


class ReadCountStore(CountingStore):
    reads: dict[str, int]

    async def list_sessions(self, scope="all"):
        self.reads["sessions"] = self.reads.get("sessions", 0) + 1
        return await super().list_sessions(scope)

    async def list_minutes(self):
        self.reads["minutes"] = self.reads.get("minutes", 0) + 1
        return await super().list_minutes()

    async def list_tasks(self, *, session_id=None):
        self.reads["tasks"] = self.reads.get("tasks", 0) + 1
        return await super().list_tasks(session_id=session_id)


async def _setup_recall(tmp_path, *, mode="auto", lines=((ASK, 5000, 10000, "pt"),), fail=False, store=None):
    if store is None:
        store = ReadCountStore(tmp_path / "db.sqlite")
        store.reads = {}
        await store.initialize()
    past = datetime.now(tz=UTC) - timedelta(days=3)
    a = Session(id=new_id(), title=TITLE_A, started_at=past, ended_at=past, status="stopped", language="pt")
    await store.create_session(a)
    await store.save_summary(Summary(id=new_id(), session_id=a.id, highlights=[],
                                     decisions=["Entrega da proposta ao cliente no dia 15"], action_items=[],
                                     raw_text="", created_at=past, notes_markdown=NOTES_A))
    b = Session(id=new_id(), title="B", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                language="pt")
    await store.create_session(b)
    for i, (text, start, end, lang) in enumerate(lines):
        await store.add_segment(TranscriptSegment(id=f"q{i}-{new_id()}", session_id=b.id, start_ms=start, end_ms=end,
                                                  text=text, speaker_cluster="v1", source="loopback", language=lang))
    await store.set_setting("advisor_mode", mode)
    bus = EventBus()
    capture = FakeCapture(b.id)
    clock = Clock()
    recall = SpyRecall(store, fail=fail)
    llm = await _openai(store)
    llm.answers = [CITED]
    service = AdvisorService(store, bus, capture, FakeBrief(), ui_language=lambda: "pt", clock=clock, recall=recall,
                             llm=llm)
    queue = await bus.subscribe()
    return SimpleNamespace(store=store, capture=capture, clock=clock, service=service, queue=queue, a=a, b=b,
                           recall=recall, llm=llm)


async def _say_again(env, text: str = ASK) -> None:
    """A mesma pergunta numa fala nova da gravação B, 5 s depois da última."""
    last = (await env.store.list_segments(env.b.id))[-1]
    await env.store.add_segment(TranscriptSegment(id=new_id(), session_id=env.b.id, start_ms=last.end_ms + 1000,
                                                  end_ms=last.end_ms + 5000, text=text, speaker_cluster="v1",
                                                  source="loopback", language="pt"))


async def _rows(store) -> int:
    import aiosqlite

    async with aiosqlite.connect(store._path) as db:
        return (await (await db.execute("SELECT count(*) FROM advisor_comments")).fetchone())[0]


async def test_c55_recall_tick_stores_and_publishes_once(tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    env = await _setup_recall(tmp_path)
    comment = await _fire(env, 16)  # pergunta ao grupo sem resposta há 15 s
    assert comment is not None and comment.kind == "answer"
    assert comment.source_kind == "decision" and comment.source_session_id == env.a.id
    assert comment.quote == "Entrega da proposta ao cliente no dia 15"
    [event] = _events(env.queue)
    assert event["comment"]["source"]["title"] == TITLE_A and event["comment"]["source"]["started_at"]
    assert "quote" not in event["comment"] and "dedupe_key" not in event["comment"]
    for _ in range(4):
        env.clock.t += 10
        assert await env.service.tick() is None
    assert len(env.recall.calls) == 1
    records = [r for r in caplog.records if r.name.startswith("droidnote")]
    for secret in (ASK, "Entrega da proposta", "ZZ-TITLE-A", NOTES_A.strip()):
        assert not any(secret in r.getMessage() for r in records)
    assert any("kind=answer" in r.getMessage() for r in records)


async def test_c55_kinds_off_modes_busy_and_failure(tmp_path) -> None:
    env = await _setup_recall(tmp_path / "off")
    await env.store.set_setting("advisor_kinds_off", '["answer", "remind", "correct", "alert"]')
    await _fire(env, 16)
    assert env.recall.calls == [] and env.llm.calls == []
    for mode in ("off", "ask"):
        env = await _setup_recall(tmp_path / mode, mode=mode)
        await _fire(env, 16)
        assert env.recall.calls == []
    env = await _setup_recall(tmp_path / "busy")
    env.capture.busy = True
    await _fire(env, 16)
    assert env.recall.calls == []
    env = await _setup_recall(tmp_path / "fail", fail=True)
    assert await _fire(env, 16) is None  # busca falhou: a consulta sai sem <reunioes> e a fonte citada não existe
    assert len(env.recall.calls) == 1 and await env.store.list_advisor_history(env.b.id) == []
    assert env.service._last["code"] == "partner:source"


async def test_c55a_source_deleted_while_the_model_writes(tmp_path) -> None:
    env = await _setup_recall(tmp_path)

    async def delete_source() -> None:
        await env.store.delete_session(env.a.id)

    env.llm.on_call = delete_source
    assert await _fire(env, 16) is None
    assert await _rows(env.store) == 0 and _events(env.queue) == []
    assert env.service._last["code"] == "partner:stored"


async def test_c55b_rename_reaches_event(tmp_path) -> None:
    env = await _setup_recall(tmp_path)
    await env.service.tick()
    await env.store.update_session(replace(env.a, title="Kickoff renomeado"))
    env.clock.t += 16
    assert await env.service.tick() is not None
    assert _events(env.queue)[0]["comment"]["source"]["title"] == "Kickoff renomeado"


async def test_c55c_one_read_per_tick(tmp_path) -> None:
    lines = ((ASK, 1000, 4000, "pt"), ("O treinamento da equipe comercial ficou para quando?", 5000, 8000, "pt"),
             ("a entrega da proposta ao cliente ficou para o dia 20 então", 9000, 10000, "pt"))
    env = await _setup_recall(tmp_path, lines=lines)
    await env.service.tick()  # a afirmação com número é a única consulta deste tique
    assert len(env.recall.calls) == 1 and len(env.llm.calls) == 1
    assert env.store.reads == {"sessions": 1, "minutes": 1, "tasks": 1}


async def test_c55d_ask_mode_check_now_looks_up(tmp_path) -> None:
    env = await _setup_recall(tmp_path, mode="ask")
    await env.service.tick()
    assert env.recall.calls == []
    env.clock.t += 1
    first = await env.service.check_now()
    assert [c.kind for c in first] == ["answer"] and first[0].source_title == TITLE_A
    assert first[0].origin == "asked" and len(env.recall.calls) == 1
    assert await env.service.check_now() == []  # a mesma resposta já mostrada: repetição
    assert len(env.recall.calls) == 2


async def test_c55e_check_now_while_busy(tmp_path) -> None:
    env = await _setup_recall(tmp_path, mode="ask")
    env.capture.busy = True
    assert [c.kind for c in await env.service.check_now()] == []
    assert env.recall.calls == [] and env.llm.calls == []


async def test_c55g_trashed_between_insert_and_read(tmp_path, monkeypatch) -> None:
    env = await _setup_recall(tmp_path)
    await env.service.tick()
    joined = env.store.list_advisor_comments

    async def trash_first(session_id):
        await env.store.set_session_deleted(env.a.id, datetime.now(tz=UTC))
        return await joined(session_id)

    monkeypatch.setattr(env.store, "list_advisor_comments", trash_first)
    env.clock.t += 16
    assert await env.service.tick() is None
    assert _events(env.queue) == []
    assert [c.kind for c in await env.store.list_advisor_history(env.b.id)] == ["answer"]


# ================================================ só com OpenAI, chave e aviso aceito


class FeedbackSpyStore(CountingStore):
    feedback_reads = 0

    async def list_advisor_feedback(self, limit: int = 200):
        self.feedback_reads += 1
        return await super().list_advisor_feedback(limit)


async def _every_kind(tmp_path, provider: str):
    """Reunião ao vivo com pergunta, tarefa aberta e fim marcado: hoje cada espécie tem candidata."""
    task = TaskItem(id="T1", text="Enviar o contrato assinado ao jurídico", created_at=datetime.now(tz=UTC))
    env = await _setup(tmp_path, brief=FakeBrief([task]))
    env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=5)
    env.llm.provider = provider
    return env


async def test_a2_local_engine_stores_nothing(tmp_path) -> None:
    env = await _every_kind(tmp_path, "neste_pc")
    for _ in range(6):
        env.clock.t += 60
        assert await env.service.tick() is None
    assert await env.service.check_now() == []
    assert await env.store.list_advisor_comments(env.session.id) == []
    assert env.llm.calls == [] and env.store.segment_reads == 0
    assert await env.store.get_setting("advisor_mode") == "auto"


async def test_a4_switch_to_openai_needs_no_other_write(tmp_path) -> None:
    env = await _every_kind(tmp_path, "neste_pc")
    await _fire(env, 45)
    assert await env.store.list_advisor_comments(env.session.id) == []
    env.llm.provider = "openai"
    assert await env.service.tick() is not None


@pytest.mark.parametrize("missing", ["asr_api_key", "openai_disclaimer_accepted"])
async def test_a4_openai_without_key_or_notice_stores_nothing(tmp_path, missing) -> None:
    env = await _every_kind(tmp_path, "openai")
    await env.store.set_setting(missing, "")
    assert await _fire(env, 45) is None and await env.service.check_now() == []
    assert env.llm.calls == []


async def test_b4_status_idle(tmp_path) -> None:
    env = await _setup(tmp_path)
    env.llm.provider = "neste_pc"
    env.capture.state.recording = False
    status = await env.service.status()
    assert set(status) == {"available", "web", "last", "counts", "caps"}
    assert status["available"] == "needs_openai" and status["web"] == "off" and status["last"] is None
    keys = {"partner", "web_session", "web_day", "day"}
    assert status["counts"] == dict.fromkeys(keys, 0)
    assert status["caps"] == {"partner": 120, "web_session": 5, "web_day": 20, "day": 400}


async def test_b4_status_day_counts_fail_closed(tmp_path) -> None:
    env = await _setup(tmp_path)
    today = datetime.now(tz=UTC).astimezone().date().isoformat()
    await env.store.set_setting("advisor_usage", f'{{"day": "{today}", "n": 7}}')
    await env.store.set_setting("advisor_web_usage", '{"day": "2000-01-01", "day_n": 9}')
    counts = (await env.service.status())["counts"]
    assert counts["day"] == 7 and counts["web_day"] == 0
    await env.store.set_setting("advisor_usage", "x")
    assert (await env.service.status())["counts"]["day"] == 400


async def test_b4_status_event_only_on_change(tmp_path) -> None:
    env = await _setup(tmp_path)
    await env.service.publish_status()  # a primeira leitura é a base (B-17): nada publicado
    await env.service.publish_status()
    assert _events(env.queue, status=True) == []
    env.llm.provider = "neste_pc"
    await env.service.publish_status()
    [event] = _events(env.queue, status=True)
    assert event["session_id"] == env.session.id and event["status"]["available"] == "needs_openai"


async def test_b4_feedback_changed_reloads(tmp_path) -> None:
    store = FeedbackSpyStore(tmp_path / "spy.sqlite")
    await store.initialize()
    env = await _setup(tmp_path)
    service = AdvisorService(store, env.bus, env.capture, FakeBrief(), ui_language=lambda: "pt", clock=env.clock,
                             llm=await _openai(store))
    await store.set_setting("advisor_mode", "auto")
    await store.create_session(env.session)
    for _ in range(3):
        await service.tick()
    assert store.feedback_reads == 1
    service.feedback_changed()
    await service.tick()
    await service.tick()
    assert store.feedback_reads == 2


async def test_b4_pause_keeps_recording_state(tmp_path) -> None:
    env = await _setup(tmp_path)
    await env.service.tick()
    env.service._partner_calls, env.service._last = 3, {"kind": "partner", "code": "shown", "at_ms": 1}
    env.service._state = {"assunto": "lote"}
    env.capture.state.paused = True
    await env.service.tick()
    env.capture.state.paused = False
    await env.service.tick()
    status = await env.service.status()
    assert status["counts"]["partner"] == 3 and status["last"]["code"] == "shown"
    assert env.service._state == {"assunto": "lote"}  # a pausa não apaga o estado da reunião
    other = Session(id=new_id(), title="Outra", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                    capture_mode="meeting")
    await env.store.create_session(other)
    env.capture.state.session_id = other.id
    await env.service.tick()
    status = await env.service.status()
    assert status["counts"]["partner"] == 0 and status["last"] is None and env.service._state == {}


def test_b4_comment_out_has_relevant() -> None:
    from app.domain.models import AdvisorComment

    row = AdvisorComment(id="c", session_id="s", at_ms=0, kind="question", text="t", dedupe_key="question:x",
                         origin="rule", created_at=datetime.now(tz=UTC), relevant=False)
    assert advisor_module.comment_out(row)["relevant"] is False
    assert advisor_module.comment_out(replace(row, relevant=None))["relevant"] is None


# ================================================ teto antigo guardado não vale


async def test_a28_stored_advisor_max_is_ignored(tmp_path) -> None:
    lines = ((ASK, 5000, 10000, "pt"), ("Quem valida o schema do pedido antes da entrega?", 12000, 16000, "pt"))
    env = await _setup_recall(tmp_path, lines=lines)
    await env.store.set_setting("advisor_max", "3")
    # A pergunta mais nova vai primeiro (schema), depois a da entrega, que cita a reunião anterior.
    env.llm.answers = [json.dumps({"acao": "responder", "fontes": ["conversa"],
                                   "texto": "A equipe de dados valida o schema antes da entrega."}), CITED]
    task = TaskItem(id="T1", text="Enviar o contrato assinado ao jurídico", created_at=datetime.now(tz=UTC))
    await env.store.save_task(task)
    env.service._brief = FakeBrief([task])
    kinds = []
    for _ in range(50):  # um tique a cada 35 s: espaço mínimo, intervalo entre avisos e tarefa aos 15 min
        comment = await env.service.tick()
        if comment is not None:
            kinds.append(comment.kind)
            if comment.kind == "task":  # o fim marcado chega depois: o aviso de tempo é o quarto
                env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=5)
        env.clock.t += 35
    assert len(kinds) > 3 and {"answer", "task", "time"} <= set(kinds)


# ------------------------------------------- CP3: um código que dura vai ao status uma vez, não a cada tique




# ================================================ o status depois de cada desfecho


def _a40_cases():
    from tests import test_advisor_outside as out

    no_cite = json.loads((Path(__file__).parent / "fixtures" / "advisor_web" / "cite_other_host.json")
                         .read_text("utf-8"))["payload"]
    say = json.dumps({"acao": "responder", "texto": "O limite do índice depende do plano contratado.",
                      "fontes": ["conversa"]})
    search = json.dumps({"acao": "pesquisar", "pesquisa": "Qual o limite de tamanho de índice no plano gratuito?"})
    return {
        "capped_web_day": ({"path": "web", "answers": (search,)}, "capped:web_day"),
        "timeout": ({"answers": (say,)}, "timeout"),
        "no_cite": ({"path": "web", "payloads": (no_cite,), "answers": (search,)}, "web:no_cite"),
        "silent": ({"answers": (json.dumps({"acao": "silencio"}),)}, "partner:silent"),
        "shown": ({"answers": (say,)}, "shown"),
    }, out


@pytest.mark.parametrize("case", ["capped_web_day", "timeout", "no_cite", "silent", "shown"])
async def test_a40_status_after_each_outcome(tmp_path, monkeypatch, case) -> None:
    from app.application import advisor_web
    from app.schemas.api import AdvisorStatusOut

    cases, out = _a40_cases()
    kw, code = cases[case]
    env = await out._setup(tmp_path, **kw)
    person = await env.store.create_person("Marina Prado")
    if case == "capped_web_day":
        today = datetime.now(tz=UTC).astimezone().date().isoformat()
        await env.store.set_setting("advisor_web_usage", json.dumps({"day": today, "day_n": advisor_web.WEB_DAY_MAX}))
    if case == "timeout":
        monkeypatch.setattr(advisor_module, "PARTNER_BUDGET_S", 0.01)
        env.llm.delay = 1.0
    await out._fire(env, 20)
    [*_, event] = _events(env.queue, status=True)
    status = event["status"]
    assert status["last"]["code"] == code and status["last"]["kind"] == "partner"
    assert set(status["last"]) == {"kind", "code", "at_ms"}
    hello = AdvisorStatusOut.model_validate(await env.service.status()).model_dump()
    assert hello == status
    dumped = json.dumps(status, ensure_ascii=False)
    for banned in ("Arquivo Norte", "depende do plano", "http", "example", "ZZ-TITLE-MARK", "Marina", person.id):
        assert banned not in dumped, banned
    assert status["counts"]["partner"] == len(env.llm.calls)
    assert status["counts"]["web_session"] == len(env.web.calls)
    assert status["counts"]["day"] == len(env.llm.calls) + len(env.web.calls)


# ------------------------------------------- um código que dura vai ao status uma vez, não a cada tique


async def test_cp3_lasting_code_one_status_event(tmp_path) -> None:
    from tests import test_advisor_outside as out

    env = await out._setup(tmp_path, active=1, lines=(("Você pode confirmar o prazo de entrega do contrato?", 5000,
                                                        10000, "loopback"),))
    assert (await env.service.status())["last"] is None  # o hello: a base do primeiro evento
    for _ in range(6):
        await env.service.tick()
        env.clock.t += 5
    codes = [e["status"]["last"]["code"] for e in _events(env.queue, status=True) if e["status"]["last"]]
    assert codes == ["skipped:chat_active"] and env.llm.calls == []
    env.chat.active = 0  # o código muda: o status muda de novo
    await env.service.tick()
    later = [e["status"]["last"]["code"] for e in _events(env.queue, status=True)]
    assert later and later[-1] != "skipped:chat_active" and len(env.llm.calls) == 1
