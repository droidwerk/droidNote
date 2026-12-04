"""Conselheiro S2, serviço (spec docs/specs/advisor.md: C22 a C26). Captura, briefing e relógio falsos."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import zipfile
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

QUOTE = "E quem valida o schema do pedido antes disso?"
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
                      capture_mode=capture_mode)
    await store.create_session(session)
    for text, start, end in lines:
        await store.add_segment(TranscriptSegment(id=new_id(), session_id=session.id, start_ms=start, end_ms=end,
                                                  text=text, speaker_cluster="v1", source="loopback"))
    await store.set_setting("advisor_mode", mode)
    bus = EventBus()
    capture = FakeCapture(session.id)
    clock = Clock()
    service = AdvisorService(store, bus, capture, brief or FakeBrief(), ui_language=lambda: "pt", clock=clock)
    queue = await bus.subscribe()
    return SimpleNamespace(store=store, bus=bus, capture=capture, clock=clock, service=service, queue=queue,
                           session=session)


async def _fire(env, seconds: float = 0) -> object:
    """Primeiro tique marca o relógio; o segundo, `seconds` depois, avalia."""
    await env.service.tick()
    env.clock.t += seconds
    return await env.service.tick()


def _events(queue) -> list[dict]:
    out = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor":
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


async def test_c23_auto_stores_once_and_publishes(tmp_path) -> None:
    env = await _setup(tmp_path)
    comment = await _fire(env, 45)
    assert comment is not None and comment.kind == "question" and comment.origin == "rule"
    events = _events(env.queue)
    assert len(events) == 1 and events[0]["silent"] is False and events[0]["comment"]["id"] == comment.id
    assert "dedupe_key" not in events[0]["comment"]
    env.clock.t += 10
    assert await env.service.tick() is None
    assert len(await env.store.list_advisor_comments(env.session.id)) == 1


async def test_c23_quiet_is_silent(tmp_path) -> None:
    env = await _setup(tmp_path, mode="quiet")
    assert await _fire(env, 45) is not None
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


def test_c24_no_model_no_emotion() -> None:
    assert "llm" not in inspect.signature(AdvisorService.__init__).parameters
    for name in ("advisor.py", "advisor_rules.py"):
        source = (APP / name).read_text(encoding="utf-8")
        assert "app.infrastructure.llm" not in source
        assert not re.search(r"voices|rms|monitor|energy|emotion", source)


# ------------------------------------------------------------------------- C25


async def test_c25_no_text_in_logs_or_diagnostics(tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    env = await _setup(tmp_path)
    assert await _fire(env, 45) is not None
    # Só o logger "droidnote" tem handler (core/logging.py); o DEBUG do aiosqlite mostra os parâmetros do SQL
    # e não chega ao backend.log.
    records = [r for r in caplog.records if r.name.startswith("droidnote")]
    assert not any("schema do pedido" in r.getMessage() for r in records)
    assert any("kind=question" in r.getMessage() for r in records)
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
    from dataclasses import replace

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
    assert await env.service.check_now() == []
    env.capture.busy = False
    assert [c.kind for c in await env.service.check_now()] == ["question"]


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
