"""Tarefas marcadas pela reunião (spec docs/specs/tasks-brief-live-cleanup.md, fatia S1a)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

from httpx import AsyncClient

from app.application.tasks import TaskService
from app.domain.models import ActionItem, Session, TaskItem
from app.infrastructure.persistence.sqlite import SqliteStore, new_id
from tests.conftest import auth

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


# ------------------------------------------------------------- B2: transições, sync e TaskOut

NEW_FIELDS = ("done_auto", "done_session_id", "done_session_title", "done_quote")


async def _ticked(store: SqliteStore) -> tuple[Session, Session, TaskItem]:
    """Tarefa da conversa `origin`, marcada sozinha pela conversa `ticker`."""
    origin = await _session(store, "Kickoff")
    ticker = await _session(store, "Semanal")
    task = await _auto_tick(store, await _task(store, "Enviar proposta", session_id=origin.id, owner="Bruno"), ticker.id)
    return origin, ticker, task


async def test_task_out_carries_the_new_fields(client: AsyncClient, app) -> None:
    store = app.state.container.store
    _, ticker, task = await _ticked(store)
    await _task(store, "Tarefa solta")

    rows = {row["id"]: row for row in (await client.get("/tasks", headers=auth())).json()}
    assert all(field in row for row in rows.values() for field in NEW_FIELDS)
    assert "auto_reopened" not in rows[task.id]  # só no banco
    assert rows[task.id]["done_auto"] is True
    assert rows[task.id]["done_session_id"] == ticker.id
    assert rows[task.id]["done_session_title"] == "Semanal"
    assert rows[task.id]["done_quote"] == task.done_quote

    # A conversa que marcou foi para a lixeira: a tarefa segue feita, sem título de origem.
    await store.set_session_deleted(ticker.id, datetime.now(tz=UTC))
    [row] = [row for row in (await client.get("/tasks", headers=auth())).json() if row["id"] == task.id]
    assert (row["done"], row["done_auto"], row["done_session_title"]) == (True, True, None)
    assert row["done_quote"] == task.done_quote


async def test_undo_of_an_automatic_tick_reopens_and_sticks(client: AsyncClient, app) -> None:
    # C6, parte da reabertura.
    store = app.state.container.store
    _, _, task = await _ticked(store)

    body = (await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": False})).json()
    assert (body["done"], body["done_at"]) == (False, None)
    assert (body["done_auto"], body["done_session_id"], body["done_quote"]) == (False, None, None)
    saved = await store.get_task(task.id)
    assert saved is not None and saved.auto_reopened is True

    # Marcar e desmarcar à mão depois disso não apaga o "nunca mais".
    await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": True})
    await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": False})
    saved = await store.get_task(task.id)
    assert saved is not None and saved.auto_reopened is True and saved.done_auto is False


async def test_done_true_on_an_automatic_tick_changes_nothing(client: AsyncClient, app) -> None:
    # C39.
    store = app.state.container.store
    _, ticker, task = await _ticked(store)

    body = (await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": True})).json()
    assert (body["done"], body["done_auto"]) == (True, True)
    assert (body["done_session_id"], body["done_quote"]) == (ticker.id, task.done_quote)
    assert await store.get_task(task.id) == task


async def test_user_tick_and_untick_are_not_automatic(client: AsyncClient, app) -> None:
    store = app.state.container.store
    task = await _task(store, "Comprar café")

    body = (await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": True})).json()
    assert (body["done"], body["done_auto"], body["done_quote"]) == (True, False, None)
    body = (await client.patch(f"/tasks/{task.id}", headers=auth(), json={"done": False})).json()
    assert (body["done"], body["done_auto"]) == (False, False)
    saved = await store.get_task(task.id)
    assert saved is not None and saved.auto_reopened is False  # reabrir tique da pessoa não marca nada


async def test_client_cannot_set_the_automatic_fields(client: AsyncClient, app) -> None:
    # C14.
    store = app.state.container.store
    open_task = await _task(store, "Comprar café")
    _, _, ticked = await _ticked(store)
    forged = {"done_auto": True, "done_quote": "inventada", "done_session_id": "x", "auto_reopened": True}

    body = (await client.patch(f"/tasks/{open_task.id}", headers=auth(), json={**forged, "owner": "Ana"})).json()
    assert (body["owner"], body["done_auto"], body["done_quote"], body["done_session_id"]) == ("Ana", False, None, None)
    saved = await store.get_task(open_task.id)
    assert saved is not None and saved.auto_reopened is False

    await client.patch(f"/tasks/{ticked.id}", headers=auth(), json={"done_auto": False, "done_quote": None, "auto_reopened": True})
    assert await store.get_task(ticked.id) == ticked

    created = (await client.post("/tasks", headers=auth(), json={**forged, "text": "Nova"})).json()
    assert (created["done_auto"], created["done_quote"]) == (False, None)


async def test_sync_keeps_an_automatic_tick(tmp_path) -> None:
    # C7, primeira metade: a ata refeita da conversa de origem repete a tarefa, depois não repete.
    store = await _store(tmp_path)
    origin, _, task = await _ticked(store)
    tasks = TaskService(store)

    for items in ([ActionItem("Enviar proposta", "Bruno")], [ActionItem("Agendar demo")]):
        await tasks.sync_from_summary(origin.id, items)
        assert await store.get_task(task.id) == task


async def test_sync_never_drops_or_resets_a_reopened_task(tmp_path) -> None:
    # C7, segunda metade.
    store = await _store(tmp_path)
    origin, _, task = await _ticked(store)
    tasks = TaskService(store)
    await tasks.update(task.id, done=False)

    await tasks.sync_from_summary(origin.id, [ActionItem("enviar PROPOSTA", "Bruno")])  # mesmo texto: mesma linha
    same = await store.get_task(task.id)
    assert same is not None and (same.done, same.auto_reopened) == (False, True)

    await tasks.sync_from_summary(origin.id, [ActionItem("Agendar demo")])  # a ata largou o texto: a linha fica
    kept = await store.get_task(task.id)
    assert kept is not None and (kept.done, kept.auto_reopened) == (False, True)

    # Limite conhecido: texto reescrito é outra tarefa, sem o marcador.
    rows = await tasks.sync_from_summary(origin.id, [ActionItem("Mandar a proposta comercial")])
    by_text = {row.text: row for row in rows}
    assert by_text["enviar PROPOSTA"].id == task.id  # a linha antiga segue aberta, com o marcador
    assert by_text["enviar PROPOSTA"].auto_reopened is True
    assert by_text["Mandar a proposta comercial"].auto_reopened is False
    assert by_text["Mandar a proposta comercial"].id != task.id
    assert "Agendar demo" not in by_text  # aberta, sem marcador e fora da ata: sai como sempre
