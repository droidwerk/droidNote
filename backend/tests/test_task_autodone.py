"""Tarefas marcadas pela reunião (spec docs/specs/tasks-brief-live-cleanup.md, fatia S1a)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

from app.domain.models import Session, TaskItem
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

OLD_TASKS = """
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    text TEXT NOT NULL,
    owner TEXT,
    due TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    done_at TEXT,
    origin TEXT NOT NULL DEFAULT 'ai',
    created_at TEXT NOT NULL
);
"""


async def _store(tmp_path) -> SqliteStore:
    store = SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    return store


async def _session(store: SqliteStore, title: str) -> Session:
    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title=title, started_at=now, ended_at=now, status="stopped")
    await store.create_session(session)
    return session


async def _task(store: SqliteStore, text: str, *, session_id: str | None = None, owner: str | None = None) -> TaskItem:
    return await store.save_task(
        TaskItem(id=new_id(), text=text, owner=owner, session_id=session_id, created_at=datetime.now(tz=UTC))
    )


async def _auto_tick(store: SqliteStore, task: TaskItem, session_id: str, quote: str = "A proposta eu já enviei ontem.") -> TaskItem:
    """O estado que o tique automático grava (tabela "State changes" da spec)."""
    return await store.save_task(
        replace(
            task,
            done=True,
            done_at=datetime.now(tz=UTC),
            done_auto=True,
            done_session_id=session_id,
            done_quote=quote,
        )
    )


# ------------------------------------------------------------- B1: colunas e store


async def test_old_database_opens_and_old_tasks_read_defaults(tmp_path) -> None:
    # C1: banco criado antes desta mudança, com uma tarefa já gravada.
    path = tmp_path / "db.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(OLD_TASKS)
        db.execute(
            "INSERT INTO tasks (id, text, done, created_at) VALUES ('t1', 'Enviar proposta', 1, ?)",
            (datetime.now(tz=UTC).isoformat(),),
        )
    store = SqliteStore(path)
    await store.initialize()
    await store.initialize()  # abrir de novo não tenta recriar as colunas

    [task] = await store.list_tasks()
    assert task.done is True
    assert task.done_auto is False
    assert task.done_session_id is None
    assert task.done_quote is None
    assert task.auto_reopened is False


async def test_save_task_round_trips_the_four_columns(tmp_path) -> None:
    store = await _store(tmp_path)
    task = await _task(store, "Enviar proposta")
    await _auto_tick(store, task, "s-1", quote="x" * 300)

    saved = await store.get_task(task.id)
    assert saved is not None
    assert (saved.done, saved.done_auto, saved.done_session_id) == (True, True, "s-1")
    assert saved.done_quote == "x" * 240  # a frase é cortada em 240 caracteres
    assert saved.auto_reopened is False

    await store.save_task(replace(saved, done=False, done_at=None, done_auto=False, done_session_id=None, done_quote=None, auto_reopened=True))
    reopened = await store.get_task(task.id)
    assert reopened is not None
    assert (reopened.done_auto, reopened.done_session_id, reopened.done_quote) == (False, None, None)
    assert reopened.auto_reopened is True


async def test_delete_session_clears_source_and_quote_but_keeps_task_done(tmp_path) -> None:
    # C13, primeira metade.
    store = await _store(tmp_path)
    origin = await _session(store, "Kickoff")
    ticker = await _session(store, "Semanal")
    task = await _auto_tick(store, await _task(store, "Enviar proposta", session_id=origin.id), ticker.id)
    other = await _auto_tick(store, await _task(store, "Revisar contrato", session_id=origin.id), origin.id)

    await store.delete_session(ticker.id)

    saved = await store.get_task(task.id)
    assert saved is not None
    assert (saved.done, saved.done_auto) == (True, True)
    assert saved.done_at is not None
    assert (saved.done_session_id, saved.done_quote) == (None, None)
    untouched = await store.get_task(other.id)  # marcada por outra sessão: fica como está
    assert untouched is not None
    assert (untouched.done_session_id, untouched.done_quote) == (origin.id, other.done_quote)


async def test_purge_transcript_clears_only_the_quote(tmp_path) -> None:
    # C13, segunda metade.
    store = await _store(tmp_path)
    origin = await _session(store, "Kickoff")
    ticker = await _session(store, "Semanal")
    task = await _auto_tick(store, await _task(store, "Enviar proposta", session_id=origin.id), ticker.id)

    await store.purge_transcript(ticker.id)

    saved = await store.get_task(task.id)
    assert saved is not None
    assert (saved.done, saved.done_auto, saved.done_session_id) == (True, True, ticker.id)
    assert saved.done_quote is None
