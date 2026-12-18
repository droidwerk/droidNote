"""Conselheiro S2, store (spec docs/specs/advisor.md: C20, C21, C44 parte do store, C45)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import aiosqlite
import pytest

from app.domain.models import ADVISOR_TEXT_MAX, AdvisorComment, Session, Summary, TaskItem, TranscriptSegment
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

    assert await store.add_advisor_comment(_comment(s.id, "question:z", text="a" * 801))
    stored = {c.dedupe_key: c for c in await store.list_advisor_comments(s.id)}
    assert len(stored["question:z"].text) == ADVISOR_TEXT_MAX == 800  # A-55
    assert stored["question:z"].relevant is None
    # Sem fonte nas quatro espécies da S2.
    assert stored["question:z"].source_kind is None and stored["question:z"].quote is None
    # B-5: citação de 600 caracteres fica inteira.
    web = replace(_comment(s.id, "outside:w", kind="outside"), source_kind="web", source_url="https://e.example/a",
                  quote="q" * 600)
    assert await store.add_advisor_comment(web)
    assert {c.dedupe_key: c for c in await store.list_advisor_comments(s.id)}["outside:w"].quote == "q" * 600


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
    other = await _segment(store, s.id, "Outra fala da mesma janela de quatro minutos")
    anchored = [f"{prefix}:{seg.id}" for prefix in ("question", "fact", "recall", "outside", "suggestion")]
    for i, key in enumerate(anchored):
        await store.add_advisor_comment(_comment(s.id, key, kind=key.split(":")[0], at_ms=60_000 + i))
    await store.add_advisor_comment(_comment(s.id, f"suggestion:{other.id}", kind="suggestion", at_ms=70_000))
    await store.add_advisor_comment(_comment(s.id, "time:10", kind="time", at_ms=80_000))

    await store.save_segment(replace(seg, speaker_cluster="v2", speaker_id=None))
    await store.save_segment(seg)  # mesmo texto: nada sai
    assert set(anchored) <= set(await _keys(store, s.id))

    await store.save_segment(replace(seg, text="E quem valida o pedido?"))
    assert await _keys(store, s.id) == [f"suggestion:{other.id}", "time:10"]

    # B-6 (legal L-2): uma sugestão por linha-base na reunião.
    assert await store.add_advisor_comment(_comment(s.id, f"suggestion:{other.id}", kind="suggestion")) is False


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


# ================================================================ S4 (C53, C54, list_minutes)

NOTES = "## Decisões\n- **Entrega da proposta no dia 15**\n- Outra linha qualquer da ata aqui\n"


async def _minutes(store: SqliteStore, session_id: str, notes: str = NOTES, decisions=("Entrega da proposta no dia 15",)):
    await store.save_summary(Summary(id=new_id(), session_id=session_id, highlights=[], decisions=list(decisions),
                                     action_items=[], raw_text="", created_at=datetime.now(tz=UTC),
                                     notes_markdown=notes))


def _recall(b_id: str, a_id: str, *, source_kind: str, source_id: str | None = None, quote: str = "q",
            key: str | None = None, kind: str = "recall") -> AdvisorComment:
    return AdvisorComment(
        id=new_id(), session_id=b_id, at_ms=60_000, kind=kind, text=f"Dito em outra reunião: “{quote}”",
        dedupe_key=key or f"question:{new_id()}", origin="rule", created_at=datetime.now(tz=UTC),
        source_kind=source_kind, source_session_id=a_id, source_id=source_id, quote=quote,
    )


async def _count(store: SqliteStore) -> int:
    async with aiosqlite.connect(store._path) as db:
        return (await (await db.execute("SELECT count(*) FROM advisor_comments")).fetchone())[0]


async def test_c53_columns_and_errors(tmp_path) -> None:
    store = await _store(tmp_path)
    with sqlite3.connect(tmp_path / "db.sqlite") as db:
        cols = {row[1] for row in db.execute("PRAGMA table_info(advisor_comments)")}
    assert {"source_kind", "source_session_id", "source_id", "source_ms", "source_url", "quote", "relevant"} <= cols
    a, b = await _session(store, "A"), await _session(store, "B")
    bad = [
        replace(_recall(b.id, a.id, source_kind="decision", quote="schema do pedido"), source_kind="mood"),
        replace(_recall(b.id, a.id, source_kind="web", quote="schema do pedido"), source_session_id=None),
        replace(_recall(b.id, a.id, source_kind="decision", quote="schema do pedido"), source_session_id=None),
    ]
    for comment in bad:
        with pytest.raises(ValueError) as err:
            await store.add_advisor_comment(comment, source_text=NOTES)
        assert str(err.value) == "advisor source"
    with pytest.raises(ValueError, match="advisor source"):
        await store.add_advisor_comment(_recall(b.id, a.id, source_kind="decision"))  # sem source_text


async def test_c53_join_title_rename_trash_restore(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "Kickoff A"), await _session(store, "B")
    await _minutes(store, a.id)
    comment = _recall(b.id, a.id, source_kind="decision", quote="Entrega da proposta no dia 15")
    assert await store.add_advisor_comment(comment, source_text=NOTES)
    [row] = await store.list_advisor_comments(b.id)
    assert row.source_title == "Kickoff A" and row.source_started_at == a.started_at
    await store.update_session(replace(a, title="Kickoff novo"))
    assert (await store.list_advisor_comments(b.id))[0].source_title == "Kickoff novo"
    await store.set_session_deleted(a.id, datetime.now(tz=UTC))
    assert await store.list_advisor_comments(b.id) == []
    assert len(await store.list_advisor_history(b.id)) == 1  # conta no teto e na chave
    await store.set_session_deleted(a.id, None)
    assert len(await store.list_advisor_comments(b.id)) == 1


async def test_list_minutes_newest_and_no_trash(tmp_path) -> None:
    store = await _store(tmp_path)
    a, t = await _session(store, "A"), await _session(store, "T")
    await _minutes(store, a.id, notes="velha", decisions=())
    await _minutes(store, a.id)  # save_summary troca a linha
    await _minutes(store, t.id)
    await store.set_session_deleted(t.id, datetime.now(tz=UTC))
    assert await store.list_minutes() == [(a.id, NOTES, ["Entrega da proposta no dia 15"])]


# ------------------------------------------------------------------ C54 (a) a (e)


async def _ab_segment(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    seg = await _segment(store, a.id, "A entrega da proposta ficou para o dia 15 com o cliente")
    await store.add_advisor_comment(_recall(b.id, a.id, source_kind="segment", source_id=seg.id), source_text=seg.text)
    await store.add_advisor_comment(_comment(b.id, "time:10", kind="time"))
    return store, a, b, seg


async def test_c54a_segment_source(tmp_path) -> None:
    store, a, b, seg = await _ab_segment(tmp_path)
    await store.save_segment(replace(seg, speaker_cluster="v9"))
    assert len(await _keys(store, b.id)) == 2
    await store.save_segment(replace(seg, text="outra fala"))
    assert await _keys(store, b.id) == ["time:10"]

    store, a, b, seg = await _ab_segment(tmp_path / "p")
    await store.purge_transcript(a.id)
    assert await _keys(store, b.id) == ["time:10"]


@pytest.mark.parametrize("via", ["notes", "summary"])
@pytest.mark.parametrize(("notes", "kept"), [
    ("Intro qualquer\n- **Entrega da proposta no dia 15**\n", True),
    ("Entrega da proposta no dia 15\n", True),
    ("- Entrega da proposta no dia 20\n", False),
    ("Nada mais aqui\n", False),
])
async def test_c54b_minutes_source(tmp_path, via, notes, kept) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _minutes(store, a.id)
    await store.add_advisor_comment(
        _recall(b.id, a.id, source_kind="decision", quote="Entrega da proposta no dia 15"), source_text=NOTES)
    if via == "notes":
        await store.save_summary_notes(a.id, notes)
    else:
        await _minutes(store, a.id, notes=notes)
    assert (len(await _keys(store, b.id)) == 1) is kept


async def test_c54c_task_source(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    task = await _task(store, a.id, "Revisar a proposta de 15 páginas")
    await store.add_advisor_comment(_recall(b.id, a.id, source_kind="task", source_id=task.id), source_text=task.text)
    await store.save_task(replace(task, done=True, done_at=datetime.now(tz=UTC)))
    assert len(await _keys(store, b.id)) == 1
    await store.save_task(replace(task, text="Revisar a proposta de 20 páginas"))
    assert await _keys(store, b.id) == []

    await store.add_advisor_comment(
        _recall(b.id, a.id, source_kind="task", source_id=task.id), source_text="Revisar a proposta de 20 páginas")
    assert len(await _keys(store, b.id)) == 1
    await store.delete_task(task.id)
    assert await _keys(store, b.id) == []


@pytest.mark.parametrize("source_kind", ["decision", "minutes", "task", "segment"])
async def test_c54d_delete_source_session(tmp_path, source_kind) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _minutes(store, a.id)
    raw, source_id = NOTES, None
    if source_kind == "task":
        task = await _task(store, a.id)
        raw, source_id = task.text, task.id
    if source_kind == "segment":
        seg = await _segment(store, a.id, "A entrega da proposta ficou para o dia 15 com o cliente")
        raw, source_id = seg.text, seg.id
    assert await store.add_advisor_comment(
        _recall(b.id, a.id, source_kind=source_kind, source_id=source_id), source_text=raw)
    await store.add_advisor_comment(_comment(b.id, "time:10", kind="time"))
    await store.delete_session(a.id)
    assert await _keys(store, b.id) == ["time:10"]
    assert await _count(store) == 1


async def test_c54e_fact_anchor(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _minutes(store, a.id)
    s = await _segment(store, b.id, "a entrega da proposta ao cliente ficou para o dia 20 então")
    await store.add_advisor_comment(
        _recall(b.id, a.id, source_kind="decision", key=f"fact:{s.id}", kind="fact"), source_text=NOTES)
    assert len(await _keys(store, b.id)) == 1
    await store.save_segment(replace(s, text="a entrega ficou para o dia 21"))
    assert await _keys(store, b.id) == []


# ------------------------------------------------------------------ C54 (f) insert guardado


@pytest.mark.parametrize("change", [
    "none", "deleted", "trash", "segment_text", "purged", "task_text", "task_deleted", "summary", "summary_notes",
])
async def test_c54f_guarded_insert(tmp_path, change) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _minutes(store, a.id)
    seg = await _segment(store, a.id, "A entrega da proposta ficou para o dia 15 com o cliente")
    task = await _task(store, a.id)
    source_kind, source_id, raw = {
        "segment_text": ("segment", seg.id, seg.text), "purged": ("segment", seg.id, seg.text),
        "task_text": ("task", task.id, task.text), "task_deleted": ("task", task.id, task.text),
    }.get(change, ("decision", None, NOTES))
    if change == "deleted":
        await store.delete_session(a.id)
    if change == "trash":
        await store.set_session_deleted(a.id, datetime.now(tz=UTC))
    if change == "segment_text":
        await store.save_segment(replace(seg, text="outra fala"))
    if change == "purged":
        await store.purge_transcript(a.id)
    if change == "task_text":
        await store.save_task(replace(task, text="outra tarefa"))
    if change == "task_deleted":
        await store.delete_task(task.id)
    if change == "summary":
        await _minutes(store, a.id, notes=NOTES + "mais\n")
    if change == "summary_notes":
        await store.save_summary_notes(a.id, NOTES + "mais\n")
    before = await _count(store)
    stored = await store.add_advisor_comment(
        _recall(b.id, a.id, source_kind=source_kind, source_id=source_id), source_text=raw)
    assert stored is (change == "none")
    assert await _count(store) == before + (change == "none")
    if stored:
        with sqlite3.connect(tmp_path / "db.sqlite") as db:
            row = db.execute("SELECT * FROM advisor_comments WHERE session_id = ?", (b.id,)).fetchone()
        assert NOTES not in [str(value) for value in row]


async def test_c54f_no_source_and_web_pass(tmp_path) -> None:
    store = await _store(tmp_path)
    b = await _session(store, "B")
    assert await store.add_advisor_comment(_comment(b.id, "time:10", kind="time"))
    web = replace(_recall(b.id, "x", source_kind="web", kind="question"), source_session_id=None,
                  source_url="https://e.example/a")
    assert await store.add_advisor_comment(web)


# ============================================================ advisor 2.6.1 B1 (backend.md B-1 a B-5)

# Texto literal da tabela no 2.6.0 (16 colunas), para montar um banco antigo.
SCHEMA_260 = """
CREATE TABLE advisor_comments (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    at_ms INTEGER NOT NULL,
    seek_ms INTEGER,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    origin TEXT NOT NULL,
    worded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    source_kind TEXT,
    source_session_id TEXT,
    source_id TEXT,
    source_ms INTEGER,
    source_url TEXT,
    quote TEXT
);
CREATE UNIQUE INDEX idx_advisor_session_key ON advisor_comments(session_id, dedupe_key);
"""
COLS_260 = ("id, session_id, at_ms, seek_ms, kind, text, dedupe_key, origin, worded, created_at, "
            "source_kind, source_session_id, source_id, source_ms, source_url, quote")


async def _store_260(tmp_path) -> tuple[SqliteStore, list[tuple]]:
    """Banco no formato 2.6.0 com três linhas e advisor_max = 3; devolve as linhas escritas."""
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await store.set_setting("advisor_max", "3")
    quote = "Erro de exportação volta na sprint " + "x" * 103 + "…"
    assert len(quote) == 139
    now = datetime.now(tz=UTC).isoformat()
    rows = [
        ("r1", b.id, 60_000, 58_000, "recall", f"Dito em outra reunião: “{quote}”", "question:s1", "rule", 0, now,
         "decision", a.id, None, None, None, quote),
        ("t1", b.id, 90_000, None, "task", "Tarefa aberta: enviar o contrato.", "task:t1", "rule", 0, now,
         None, None, None, None, None, None),
        ("o1", b.id, 120_000, 119_000, "outside", "Segundo a fonte, sim.", "question:s2", "rule", 1, now,
         "web", None, None, None, "https://e.example/a", None),
    ]
    with sqlite3.connect(store._path) as db:
        db.executescript("DROP TABLE advisor_comments;" + SCHEMA_260)
        db.executemany(f"INSERT INTO advisor_comments ({COLS_260}) VALUES ({','.join('?' * 16)})", rows)
    return store, rows


def _columns(path) -> list[tuple[str, str]]:
    with sqlite3.connect(path) as db:
        return [(row[1], row[2]) for row in db.execute("PRAGMA table_info(advisor_comments)")]


async def test_b1_new_database_has_relevant(tmp_path) -> None:
    store = await _store(tmp_path)
    cols = _columns(store._path)
    names = [name for name, _ in cols]
    assert names.count("relevant") == 1
    assert dict(cols)["relevant"] == "INTEGER"
    assert names.index("relevant") == names.index("quote") + 1


async def test_b1_upgrade_from_260_database(tmp_path) -> None:
    store, written = await _store_260(tmp_path)
    await store.initialize()
    await store.initialize()
    assert [name for name, _ in _columns(store._path)].count("relevant") == 1
    with sqlite3.connect(store._path) as db:
        assert db.execute(f"SELECT {COLS_260} FROM advisor_comments ORDER BY id").fetchall() == sorted(written)
        assert db.execute("SELECT count(*) FROM advisor_comments").fetchone()[0] == 3
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_advisor_session_key'").fetchone()
    history = await store.list_advisor_history(written[0][1])
    assert len(history) == 3 and all(c.relevant is None for c in history)
    assert await store.get_setting("advisor_max") == "3"
    assert await store.add_advisor_comment(_comment(written[0][1], "time:10", kind="time"))
    # A linha de B-2 com set_advisor_relevance fica na fatia K2 (build-order.md).


@pytest.mark.parametrize("shape", ["new", "upgraded"])
async def test_b1_relevant_check_constraint(tmp_path, shape) -> None:
    if shape == "new":
        store = await _store(tmp_path)
        s = await _session(store)
        await store.add_advisor_comment(_comment(s.id, "time:10", kind="time"))
    else:
        store, _ = await _store_260(tmp_path)
        await store.initialize()
    with sqlite3.connect(store._path) as db:
        for value in (None, 0, 1):
            db.execute("UPDATE advisor_comments SET relevant = ?", (value,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE advisor_comments SET relevant = 2")


async def test_b1_suggestion_kind_and_text_ceiling(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    suggestion = replace(_comment(s.id, "suggestion:seg1", kind="suggestion", text="Vale fechar o prazo agora."),
                         worded=True, seek_ms=42_000)
    assert await store.add_advisor_comment(suggestion) is True
    [row] = await store.list_advisor_comments(s.id)
    assert (row.kind, row.worded, row.seek_ms, row.source_kind, row.relevant) == ("suggestion", True, 42_000, None, None)
    with pytest.raises(ValueError):
        await store.add_advisor_comment(_comment(s.id, "mood:1", kind="mood"))


# ============================================================ advisor 2.6.1 B2 store (backend.md B-2, B-12, B-18)


async def test_b1_upgrade_old_row_takes_a_vote(tmp_path) -> None:
    """Última linha de B-2: a linha antiga aceita resposta."""
    store, written = await _store_260(tmp_path)
    await store.initialize()
    session_id = written[0][1]
    assert await store.set_advisor_relevance(session_id, "r1", False) is True
    assert {c.id: c for c in await store.list_advisor_history(session_id)}["r1"].relevant is False


async def test_b2_set_and_clear_relevance(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    c = _comment(a.id, "time:10", kind="time")
    await store.add_advisor_comment(c)
    for value in (False, True, None):
        assert await store.set_advisor_relevance(a.id, c.id, value) is True
        assert (await store.list_advisor_comments(a.id))[0].relevant is value
    assert await store.set_advisor_relevance(b.id, c.id, True) is False  # comentário de outra sessão
    assert await store.set_advisor_relevance(a.id, "nada", True) is False
    assert (await store.list_advisor_comments(a.id))[0].relevant is None


async def _answered(store: SqliteStore, session_id: str, key: str, relevant: bool | None, minutes: int,
                    **source) -> AdvisorComment:
    c = replace(_comment(session_id, key), created_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=minutes),
                **source)
    assert await store.add_advisor_comment(c, source_text=source.get("quote") and NOTES)
    if relevant is not None:
        assert await store.set_advisor_relevance(session_id, c.id, relevant)
    return c


async def test_b2_clear_feedback(tmp_path) -> None:
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _answered(store, a.id, "question:1", True, 1)
    await _answered(store, a.id, "question:2", False, 2)
    await _answered(store, b.id, "question:3", True, 3)
    await _answered(store, b.id, "question:4", None, 4)
    assert await store.clear_advisor_feedback() == 3
    assert await store.list_advisor_feedback() == []
    assert await _count(store) == 4  # os comentários ficam
    assert await store.clear_advisor_feedback() == 0


async def test_b2_list_feedback_order_limit_trash(tmp_path) -> None:
    store = await _store(tmp_path)
    own, other, src = await _session(store, "Own"), await _session(store, "Other"), await _session(store, "Src")
    await _minutes(store, src.id)
    old = await _answered(store, own.id, "question:1", True, 1)
    await _answered(store, own.id, "question:2", None, 2)  # sem resposta: nunca volta
    mid = await _answered(store, other.id, "question:3", False, 3)
    cited = await _answered(store, own.id, "recall:4", False, 4, source_kind="decision", source_session_id=src.id,
                            quote="Entrega da proposta no dia 15")
    ids = lambda rows: [c.id for c in rows]  # noqa: E731
    assert ids(await store.list_advisor_feedback()) == [cited.id, mid.id, old.id]
    assert ids(await store.list_advisor_feedback(limit=2)) == [cited.id, mid.id]
    assert (await store.list_advisor_feedback())[0].relevant is False

    await store.set_session_deleted(other.id, datetime.now(tz=UTC))  # própria reunião na lixeira
    assert ids(await store.list_advisor_feedback()) == [cited.id, old.id]
    await store.set_session_deleted(other.id, None)
    assert ids(await store.list_advisor_feedback()) == [cited.id, mid.id, old.id]

    await store.set_session_deleted(src.id, datetime.now(tz=UTC))  # reunião citada na lixeira
    assert ids(await store.list_advisor_feedback()) == [mid.id, old.id]
    await store.set_session_deleted(src.id, None)
    assert ids(await store.list_advisor_feedback()) == [cited.id, mid.id, old.id]


async def test_b2_participant_ids_by_session(tmp_path, monkeypatch) -> None:
    import inspect

    store = await _store(tmp_path)
    a, b, voiced = await _session(store, "A"), await _session(store, "B"), await _session(store, "Voz")
    await store.set_session_participants(a.id, ["p1", "p2"])
    await store.set_session_participants(b.id, ["p2"])
    # Fala com rótulo de voz e sem linha em session_participants: não vira chave.
    await _segment(store, voiced.id, "Bom dia a todos")

    statements: list[str] = []
    real = aiosqlite.Connection.execute

    async def spy(self, sql, *args, **kwargs):
        if "session_participants" in sql:
            statements.append(sql)
        return await real(self, sql, *args, **kwargs)

    monkeypatch.setattr(aiosqlite.Connection, "execute", spy)
    assert await store.participant_ids_by_session([a.id, b.id, "zz", voiced.id]) == {
        a.id: {"p1", "p2"}, b.id: {"p2"}}
    assert len(statements) == 1
    assert await store.participant_ids_by_session(["x' OR '1'='1"]) == {}
    assert await store.participant_ids_by_session([]) == {}

    ids = [f"s{i}" for i in range(1200)]
    with sqlite3.connect(store._path) as db:
        db.executemany("INSERT INTO session_participants (session_id, person_id) VALUES (?, ?)",
                       [(sid, f"p{i % 5}") for i, sid in enumerate(ids) if i % 7 == 0])
        single = {}
        for sid in ids:
            found = {row[0] for row in db.execute(
                "SELECT person_id FROM session_participants WHERE session_id = ?", (sid,))}
            if found:
                single[sid] = found
    statements.clear()
    assert await store.participant_ids_by_session(ids) == single
    assert len(statements) == 3

    body = inspect.getsource(SqliteStore.participant_ids_by_session)
    assert not any(word in body for word in ("people", "speaker", "voice"))


# ============================================================ advisor 2.6.1 B5 (backend.md B-29, B-30, B-33)

CASCADES = ("own_session", "cited_session", "purge_own", "anchor_edit", "task_edit", "task_delete",
            "minutes_drop", "comment_delete", "suggestion_base_edit")


async def _voted_no(tmp_path, case: str):
    """Reunião A (citada) e B (a do comentário). Um comentário com "Não" na forma que o caso pede."""
    store = await _store(tmp_path)
    a, b = await _session(store, "A"), await _session(store, "B")
    await _minutes(store, a.id)
    line = await _segment(store, b.id, "a entrega da proposta ao cliente ficou para o dia 20 então")
    if case in ("task_edit", "task_delete"):
        task = await _task(store, a.id)
        comment = _recall(b.id, a.id, source_kind="task", source_id=task.id, key=f"recall:{line.id}")
        raw = task.text
    elif case == "suggestion_base_edit":
        task, raw = None, None
        comment = replace(_comment(b.id, f"suggestion:{line.id}", kind="suggestion"), worded=True,
                          seek_ms=line.start_ms)
    else:
        task, raw = None, NOTES
        comment = _recall(b.id, a.id, source_kind="decision", key=f"recall:{line.id}",
                          quote="Entrega da proposta no dia 15")
    assert await store.add_advisor_comment(comment, source_text=raw)
    assert await store.set_advisor_relevance(b.id, comment.id, False)
    assert [c.id for c in await store.list_advisor_feedback()] == [comment.id]
    return store, a, b, line, task, comment


@pytest.mark.parametrize("case", CASCADES)
async def test_b5_vote_follows_source(tmp_path, case) -> None:
    """B-29 (A-50): cada cascata apaga o voto e o que foi aprendido com ele."""
    from app.application import advisor_rules as rules

    store, a, b, line, task, comment = await _voted_no(tmp_path, case)
    if comment.kind == "recall":  # um "Não" num registro citado bloqueia; numa sugestão só, ainda não muda o ritmo
        assert rules.learned(await store.list_advisor_feedback()) != rules.learned([])
    if case == "own_session":
        await store.delete_session(b.id)
    if case == "cited_session":
        await store.delete_session(a.id)
    if case == "purge_own":
        await store.purge_transcript(b.id)
    if case in ("anchor_edit", "suggestion_base_edit"):
        await store.save_segment(replace(line, text="a entrega ficou para o dia 21"))
    if case == "task_edit":
        await store.save_task(replace(task, text="Enviar o contrato ao financeiro"))
    if case == "task_delete":
        await store.delete_task(task.id)
    if case == "minutes_drop":
        await store.save_summary_notes(a.id, "Nada mais aqui\n")
    if case == "comment_delete":
        await store.delete_advisor_comment(b.id, comment.id)
    rows = await store.list_advisor_feedback()
    assert rows == []
    assert rules.learned(rows) == rules.learned([])


@pytest.mark.parametrize("which", ["own", "cited"])
async def test_b5_trash_hides_and_restores_vote(tmp_path, which) -> None:
    """B-30: lixeira esconde o voto; restaurar devolve a linha com o voto."""
    store, a, b, _line, _task, comment = await _voted_no(tmp_path, "anchor_edit")
    target = b if which == "own" else a
    await store.set_session_deleted(target.id, datetime.now(tz=UTC))
    assert await store.list_advisor_feedback() == []
    await store.set_session_deleted(target.id, None)
    [row] = await store.list_advisor_feedback()
    assert (row.id, row.relevant) == (comment.id, False)


TABLES_260 = [
    "advisor_comments", "chat_images", "chat_messages", "chats", "document_chunks", "document_chunks_fts",
    "document_chunks_fts_config", "document_chunks_fts_data", "document_chunks_fts_docsize",
    "document_chunks_fts_idx", "documents", "mindmaps", "people", "segment_voices", "segments", "segments_fts",
    "segments_fts_config", "segments_fts_data", "segments_fts_docsize", "segments_fts_idx", "session_memory",
    "session_notes", "session_participants", "session_tags", "session_voices", "sessions", "settings", "summaries",
    "tags", "tasks", "templates", "voiceprints",
]  # lida de um banco criado pelo SqliteStore de b027053 (2.6.0)


async def test_b5_table_list_unchanged(tmp_path) -> None:
    """B-33: nenhuma tabela nova (nem de sinais aprendidos)."""
    store = await _store(tmp_path)
    with sqlite3.connect(store._path) as db:
        names = sorted(row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    assert names == TABLES_260


# ------------------------------------------------------------------ espécies novas e fonte de documento


@pytest.mark.parametrize("kind", ["answer", "remind", "correct", "alert", "question", "recall", "fact", "outside",
                                  "suggestion"])
async def test_stored_kinds_list_vote_and_delete(tmp_path, kind) -> None:
    """Espécies de hoje e de versões antigas: gravam, listam, aceitam Sim/Não e apagam."""
    store = await _store(tmp_path)
    s = await _session(store)
    comment = _comment(s.id, f"{kind}:1", kind=kind, text="O prazo do contrato é 20/01.")
    assert await store.add_advisor_comment(comment)
    assert [c.kind for c in await store.list_advisor_comments(s.id)] == [kind]
    assert await store.set_advisor_relevance(s.id, comment.id, False)
    assert [c.relevant for c in await store.list_advisor_comments(s.id)] == [False]
    assert await store.delete_advisor_comment(s.id, comment.id)
    assert await store.list_advisor_comments(s.id) == []


async def test_unknown_kind_refused(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    with pytest.raises(ValueError, match="advisor kind"):
        await store.add_advisor_comment(_comment(s.id, "mood:1", kind="mood"))


async def _document(store: SqliteStore, *, session_id: str | None = None, chat_id: str | None = None,
                    name: str = "Contrato de fornecimento.pdf"):
    from app.domain.models import ChatDocument, DocumentChunk

    doc = ChatDocument(id=new_id(), name=name, kind="pdf", size=1, pages=1, chunks=1, chars=1,
                       created_at=datetime.now(tz=UTC), chat_id=chat_id, session_id=session_id)
    await store.save_document(doc, [DocumentChunk(doc.id, 0, "Multa de 2% por atraso na entrega.")])
    return doc


def _doc_comment(session_id: str, doc_id: str, key: str = "answer:s1", **extra) -> AdvisorComment:
    return replace(_comment(session_id, key, kind="answer", text="A multa por atraso é de 2%."),
                   source_kind="document", source_session_id=session_id, source_id=doc_id,
                   quote="Multa de 2% por atraso na entrega. " * 10, **extra)


async def test_document_source_insert_read_and_quote_cap(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    doc = await _document(store, session_id=s.id)
    assert await store.add_advisor_comment(_doc_comment(s.id, doc.id))  # sem source_text: não compara texto
    [read] = await store.list_advisor_comments(s.id)
    assert (read.source_kind, read.source_id, read.source_session_id) == ("document", doc.id, s.id)
    assert read.source_title == "Contrato de fornecimento.pdf" and read.source_started_at is None
    assert read.source_ms is None and len(read.quote) == 200


async def test_document_source_from_chat_focused_on_session(tmp_path) -> None:
    from app.domain.models import Chat

    store = await _store(tmp_path)
    s = await _session(store)
    now = datetime.now(tz=UTC)
    await store.save_chat(Chat(id=new_id(), title="Chat", created_at=now, updated_at=now, focus_session_id=s.id))
    [chat] = await store.list_chats()
    doc = await _document(store, chat_id=chat.id)
    assert await store.add_advisor_comment(_doc_comment(s.id, doc.id))
    other = await _session(store, "Outra")
    other_doc = await _document(store, session_id=other.id)
    assert not await store.add_advisor_comment(_doc_comment(s.id, other_doc.id, key="answer:s2"))
    assert not await store.add_advisor_comment(_doc_comment(s.id, "missing-doc", key="answer:s3"))
    assert [c.source_id for c in await store.list_advisor_comments(s.id)] == [doc.id]


async def test_document_source_must_be_own_session(tmp_path) -> None:
    store = await _store(tmp_path)
    s = await _session(store)
    other = await _session(store, "Outra")
    doc = await _document(store, session_id=other.id)
    with pytest.raises(ValueError, match="advisor source"):
        await store.add_advisor_comment(replace(_doc_comment(s.id, doc.id), source_session_id=other.id))
    with pytest.raises(ValueError, match="advisor source"):
        await store.add_advisor_comment(replace(_doc_comment(s.id, doc.id), source_id=None))


async def test_document_delete_keeps_comment_without_title_or_quote(tmp_path) -> None:
    from app.domain.models import Chat

    store = await _store(tmp_path)
    s = await _session(store)
    doc = await _document(store, session_id=s.id)
    now = datetime.now(tz=UTC)
    await store.save_chat(Chat(id=new_id(), title="Chat", created_at=now, updated_at=now, focus_session_id=s.id))
    [chat] = await store.list_chats()
    chat_doc = await _document(store, chat_id=chat.id, name="Orçamento.xlsx")
    assert await store.add_advisor_comment(_doc_comment(s.id, doc.id))
    assert await store.add_advisor_comment(_doc_comment(s.id, chat_doc.id, key="answer:s2"))

    assert await store.delete_document(doc.id)
    await store.delete_chat(chat.id)
    comments = await store.list_advisor_comments(s.id)
    assert [(c.kind, c.source_kind, c.source_title, c.quote) for c in comments] == [
        ("answer", "document", None, None), ("answer", "document", None, None)]
