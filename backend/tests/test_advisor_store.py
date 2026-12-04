"""Conselheiro S2, store (spec docs/specs/advisor.md: C20, C21, C44 parte do store, C45)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.models import AdvisorComment, Session, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id


async def _store(tmp_path) -> SqliteStore:
    store = SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    return store


async def _session(store: SqliteStore, title: str = "Reunião") -> Session:
    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title=title, started_at=now, ended_at=now, status="stopped")
    await store.create_session(session)
    return session


def _comment(session_id: str, key: str, *, kind: str = "question", text: str = "Uma pergunta ficou sem resposta.",
             origin: str = "rule", at_ms: int = 60_000) -> AdvisorComment:
    return AdvisorComment(
        id=new_id(), session_id=session_id, at_ms=at_ms, kind=kind, text=text, dedupe_key=key,
        origin=origin, created_at=datetime.now(tz=UTC),
    )


async def _segment(store: SqliteStore, session_id: str, text: str) -> TranscriptSegment:
    segment = TranscriptSegment(id=new_id(), session_id=session_id, start_ms=0, end_ms=4000, text=text,
                                speaker_cluster="v1", source="loopback")
    await store.add_segment(segment)
    return segment


async def _task(store: SqliteStore, session_id: str, text: str = "Enviar o contrato assinado ao jurídico") -> TaskItem:
    return await store.save_task(TaskItem(id=new_id(), text=text, session_id=session_id, created_at=datetime.now(tz=UTC)))


async def _keys(store: SqliteStore, session_id: str) -> list[str]:
    return [c.dedupe_key for c in await store.list_advisor_comments(session_id)]


# ------------------------------------------------------------------------- C20


async def test_c20_add_dedupe_validation_clip(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    assert await store.add_advisor_comment(_comment(s.id, "question:x")) is True
    assert await store.add_advisor_comment(_comment(s.id, "question:x")) is False
    assert len(await store.list_advisor_comments(s.id)) == 1

    with pytest.raises(ValueError) as err:
        await store.add_advisor_comment(_comment(s.id, "mood:1", kind="mood", text="schema do pedido"))
    assert "schema do pedido" not in str(err.value)
    with pytest.raises(ValueError):
        await store.add_advisor_comment(_comment(s.id, "question:y", origin="x"))

    assert await store.add_advisor_comment(_comment(s.id, "question:z", text="a" * 300))
    stored = {c.dedupe_key: c for c in await store.list_advisor_comments(s.id)}
    assert len(stored["question:z"].text) == 200
    # Sem fonte nas quatro espécies da S2.
    assert stored["question:z"].source_kind is None and stored["question:z"].quote is None


async def test_c20_old_database_gains_table(tmp_path) -> None:
    path = tmp_path / "db.sqlite"
    first = SqliteStore(path)
    await first.initialize()
    s = await _session(first, "Antiga")
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE advisor_comments")
    store = SqliteStore(path)
    await store.initialize()
    assert (await store.get_session(s.id)).title == "Antiga"
    assert await store.add_advisor_comment(_comment(s.id, "time:10", kind="time"))


async def test_list_order_history_and_delete_one(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    late = _comment(s.id, "question:b", at_ms=90_000)
    early = _comment(s.id, "time:10", kind="time", at_ms=30_000)
    await store.add_advisor_comment(late)
    await store.add_advisor_comment(early)
    assert [c.id for c in await store.list_advisor_comments(s.id)] == [early.id, late.id]
    assert [c.id for c in await store.list_advisor_history(s.id)] == [early.id, late.id]
    assert await store.delete_advisor_comment(s.id, early.id) is True
    assert await store.delete_advisor_comment(s.id, early.id) is False
    other = await _session(store, "Outra")
    assert await store.delete_advisor_comment(other.id, late.id) is False
    assert [c.id for c in await store.list_advisor_comments(s.id)] == [late.id]


# ------------------------------------------------------------------------- C21


async def test_c21_delete_and_purge(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    for s in (a, b):
        await store.add_advisor_comment(_comment(s.id, "question:q"))
    await store.delete_session(a.id)
    assert await store.list_advisor_comments(a.id) == []
    assert await _keys(store, b.id) == ["question:q"]

    c = await _session(store, "C")
    await store.add_advisor_comment(_comment(c.id, "question:q"))
    await store.purge_transcript(c.id)
    assert await store.list_advisor_comments(c.id) == []
    assert await _keys(store, b.id) == ["question:q"]

    d = await _session(store, "D")
    await store.add_advisor_comment(_comment(d.id, "question:q"))
    await store.set_session_deleted(d.id, datetime.now(tz=UTC) - timedelta(days=1))
    assert await _keys(store, d.id) == ["question:q"]
    await store.delete_session(d.id)  # purge_session termina aqui
    assert await store.list_advisor_comments(d.id) == []


# ------------------------------------------------------------------------- C44


async def test_c44_copy_follows_segment(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    seg = await _segment(store, s.id, "E quem valida o schema do pedido antes disso?")
    await store.add_advisor_comment(_comment(s.id, f"question:{seg.id}"))
    await store.add_advisor_comment(_comment(s.id, "time:10", kind="time"))

    await store.save_segment(replace(seg, speaker_cluster="v2", speaker_id=None))
    assert f"question:{seg.id}" in await _keys(store, s.id)

    await store.save_segment(replace(seg, text="E quem valida o pedido?"))
    assert await _keys(store, s.id) == ["time:10"]


# ------------------------------------------------------------------------- C45


async def _two_sessions_with_task_comment(tmp_path):
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    task = await _task(store, a.id)
    await store.add_advisor_comment(_comment(b.id, f"task:{task.id}", kind="task"))
    await store.add_advisor_comment(_comment(b.id, "time:10", kind="time"))
    return store, a, b, task


async def test_c45_delete_task(tmp_path) -> None:
    store, _a, b, task = await _two_sessions_with_task_comment(tmp_path)
    await store.delete_task(task.id)
    assert await _keys(store, b.id) == ["time:10"]


async def test_c45_delete_origin_session(tmp_path) -> None:
    store, a, b, _ = await _two_sessions_with_task_comment(tmp_path)
    await store.delete_session(a.id)
    assert await _keys(store, b.id) == ["time:10"]
    assert (await store.get_session(b.id)) is not None


async def test_c45_delete_session_tasks(tmp_path) -> None:
    store, a, b, _ = await _two_sessions_with_task_comment(tmp_path)
    await store.delete_session_tasks(a.id, origin="ai")
    assert await _keys(store, b.id) == ["time:10"]


async def test_c45_task_text_change_and_done(tmp_path) -> None:
    store, _a, b, task = await _two_sessions_with_task_comment(tmp_path)
    await store.save_task(replace(task, done=True, done_at=datetime.now(tz=UTC)))
    assert f"task:{task.id}" in await _keys(store, b.id)
    await store.save_task(replace(task, text="Enviar o contrato ao financeiro"))
    assert await _keys(store, b.id) == ["time:10"]


async def test_c45_trash_keeps(tmp_path) -> None:
    store, a, b, task = await _two_sessions_with_task_comment(tmp_path)
    await store.set_session_deleted(a.id, datetime.now(tz=UTC))
    assert f"task:{task.id}" in await _keys(store, b.id)


# ------------------------------------------- insert guardado (legal S2: cópia segue a fonte também no insert)


@pytest.mark.parametrize("change", ["none", "edit", "delete", "done"])
async def test_guarded_insert_task(tmp_path, change) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    task = await _task(store, a.id)
    read = task.text  # texto lido no começo da reunião
    if change == "edit":
        await store.save_task(replace(task, text="Enviar o contrato ao financeiro"))
    if change == "delete":
        await store.delete_task(task.id)
    if change == "done":
        await store.save_task(replace(task, done=True, done_at=datetime.now(tz=UTC)))
    stored = await store.add_advisor_comment(_comment(b.id, f"task:{task.id}", kind="task"), source_text=read)
    assert stored is (change == "none")
    assert await _keys(store, b.id) == ([f"task:{task.id}"] if change == "none" else [])


@pytest.mark.parametrize("change", ["none", "edit"])
async def test_guarded_insert_question(tmp_path, change) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    seg = await _segment(store, s.id, "E quem valida o schema do pedido antes disso?")
    if change == "edit":
        await store.save_segment(replace(seg, text="E quem valida o pedido?"))
    stored = await store.add_advisor_comment(_comment(s.id, f"question:{seg.id}"), source_text=seg.text)
    assert stored is (change == "none")
