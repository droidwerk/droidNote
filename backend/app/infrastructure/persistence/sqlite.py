from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import aiosqlite

from app.core.logging import get_logger
from app.core.secrets import SECRET_SETTING_KEYS, is_protected, protect_setting, unprotect_setting
from app.core.textclean import clean_text
from app.domain.models import (
    ADVISOR_DOC_QUOTE_MAX,
    ADVISOR_ORIGINS,
    ADVISOR_SOURCE_KINDS,
    ADVISOR_STORED_KINDS,
    ADVISOR_TEXT_MAX,
    AdvisorComment,
    ChatImage,
    ActionItem,
    Chat,
    ChatCitation,
    ChatDocument,
    ChatMessage,
    DocumentChunk,
    NoteTemplate,
    Person,
    Session,
    Summary,
    SummaryTopic,
    Tag,
    TaskItem,
    TranscriptSegment,
    UserNote,
)

log = get_logger("sqlite")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL,
    language TEXT,
    capture_mode TEXT NOT NULL DEFAULT 'meeting',
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    text TEXT NOT NULL,
    language TEXT,
    speaker_id TEXT,
    source TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_participants (
    session_id TEXT NOT NULL,
    person_id TEXT NOT NULL,
    PRIMARY KEY (session_id, person_id),
    FOREIGN KEY (session_id) REFERENCES sessions(id),
    FOREIGN KEY (person_id) REFERENCES people(id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
    text,
    content='segments',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS segments_ai AFTER INSERT ON segments BEGIN
    INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
END;

CREATE TRIGGER IF NOT EXISTS segments_ad AFTER DELETE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, text) VALUES('delete', old.rowid, old.text);
END;

CREATE TRIGGER IF NOT EXISTS segments_au AFTER UPDATE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, text) VALUES('delete', old.rowid, old.text);
    INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
END;

CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    highlights_json TEXT NOT NULL,
    decisions_json TEXT NOT NULL,
    action_items_json TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE
);

CREATE TABLE IF NOT EXISTS session_tags (
    session_id TEXT NOT NULL,
    tag_id TEXT NOT NULL,
    PRIMARY KEY (session_id, tag_id),
    FOREIGN KEY (session_id) REFERENCES sessions(id),
    FOREIGN KEY (tag_id) REFERENCES tags(id)
);

CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    focus_session_id TEXT
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY (chat_id) REFERENCES chats(id)
);

CREATE TABLE IF NOT EXISTS chat_images (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    data BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segment_voices (
    segment_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    dim INTEGER NOT NULL,
    embedding BLOB NOT NULL,
    frames BLOB NOT NULL,
    frame_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS session_voices (
    session_id TEXT NOT NULL,
    cluster TEXT NOT NULL,
    person_id TEXT,
    PRIMARY KEY (session_id, cluster)
);

CREATE TABLE IF NOT EXISTS session_notes (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    at_ms INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_comments (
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
    quote TEXT,
    relevant INTEGER CHECK (relevant IN (0, 1))
);

CREATE TABLE IF NOT EXISTS templates (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    body TEXT NOT NULL,
    capture_mode TEXT,
    builtin INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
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

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    chat_id TEXT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    pages INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    chars INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_chunks (
    document_id TEXT NOT NULL,
    ord INTEGER NOT NULL,
    page INTEGER,
    text TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts USING fts5(
    text,
    content='document_chunks',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS document_chunks_ai AFTER INSERT ON document_chunks BEGIN
    INSERT INTO document_chunks_fts(rowid, text) VALUES (new.rowid, new.text);
END;

CREATE TRIGGER IF NOT EXISTS document_chunks_ad AFTER DELETE ON document_chunks BEGIN
    INSERT INTO document_chunks_fts(document_chunks_fts, rowid, text) VALUES('delete', old.rowid, old.text);
END;

CREATE TABLE IF NOT EXISTS voiceprints (
    person_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    embedding BLOB NOT NULL,
    samples INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mindmaps (
    session_id TEXT PRIMARY KEY,
    origin TEXT NOT NULL DEFAULT 'auto',
    summary_id TEXT,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS session_memory (
    session_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id)
);
"""

# Ids por comando em participant_ids_by_session; o limite antigo do SQLite é 999 variáveis.
PARTICIPANT_CHUNK = 500

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_segments_session ON segments(session_id, start_ms);
CREATE INDEX IF NOT EXISTS idx_segment_voices_session ON segment_voices(session_id);
CREATE INDEX IF NOT EXISTS idx_session_notes_session ON session_notes(session_id, at_ms);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_advisor_session_key ON advisor_comments(session_id, dedupe_key);
CREATE INDEX IF NOT EXISTS idx_documents_chat ON documents(chat_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(document_id, ord);
"""


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _dump_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


class SqliteStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    async def initialize(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._path) as db:
            await db.executescript(SCHEMA)
            await _ensure_column(db, "segments", "speaker_id", "TEXT")
            await _ensure_column(db, "segments", "source", "TEXT")
            await _ensure_column(db, "summaries", "overview", "TEXT")
            await _ensure_column(db, "summaries", "topics_json", "TEXT")
            await _ensure_column(db, "summaries", "open_items_json", "TEXT")
            await _ensure_column(db, "summaries", "language", "TEXT")
            await _ensure_column(db, "summaries", "notes_markdown", "TEXT")
            await _ensure_column(db, "sessions", "capture_mode", "TEXT")
            await _ensure_column(db, "sessions", "template_id", "TEXT")
            await _ensure_column(db, "sessions", "transcript_purged_at", "TEXT")
            await _ensure_column(db, "sessions", "archived_at", "TEXT")
            await _ensure_column(db, "sessions", "paused_ms", "INTEGER")
            await _ensure_column(db, "session_notes", "kind", "TEXT")
            await _ensure_column(db, "session_notes", "ai_context", "TEXT")
            await _ensure_column(db, "segments", "speaker_cluster", "TEXT")
            await _ensure_column(db, "segments", "speaker_confidence", "REAL")
            await _ensure_column(db, "segments", "speaker_locked", "INTEGER NOT NULL DEFAULT 0")
            await _ensure_column(db, "documents", "session_id", "TEXT")
            await _ensure_column(db, "chat_messages", "style", "TEXT")
            await _ensure_column(db, "chat_messages", "interrupted", "INTEGER NOT NULL DEFAULT 0")
            await _ensure_column(db, "chats", "scope_session_ids", "TEXT NOT NULL DEFAULT '[]'")
            await _ensure_column(db, "tasks", "done_auto", "INTEGER NOT NULL DEFAULT 0")
            await _ensure_column(db, "tasks", "done_session_id", "TEXT")
            await _ensure_column(db, "tasks", "done_quote", "TEXT")
            await _ensure_column(db, "tasks", "auto_reopened", "INTEGER NOT NULL DEFAULT 0")
            await _ensure_column(db, "tasks", "done_suggested", "INTEGER NOT NULL DEFAULT 0")
            # Resposta Sim/Não do Conselheiro (2.6.1): NULL = sem resposta. Mesmo CHECK do SCHEMA.
            # ponytail: sem índice (dezenas de linhas por reunião); índice parcial quando um perfil mostrar a varredura.
            await _ensure_column(db, "advisor_comments", "relevant", "INTEGER CHECK (relevant IN (0, 1))")
            await db.executescript(INDEXES)
            await db.execute("PRAGMA journal_mode=WAL")
            try:
                # Tabela de uma versão anterior; se outro processo ainda a segura, fica para a próxima abertura.
                await db.execute("DROP TABLE IF EXISTS diagrams")
            except sqlite3.OperationalError:
                pass
            await db.execute("DROP TABLE IF EXISTS memory_messages")
            await db.execute("DROP TABLE IF EXISTS memory_threads")
            await db.commit()

    async def create_session(self, session: Session) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO sessions (id, title, started_at, ended_at, status, language, capture_mode, template_id, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    session.id,
                    session.title,
                    _dump_dt(session.started_at),
                    _dump_dt(session.ended_at),
                    session.status,
                    session.language,
                    session.capture_mode,
                    session.template_id,
                ),
            )
            await db.commit()

    async def get_session(self, session_id: str, *, include_trash: bool = False) -> Session | None:
        sql = "SELECT * FROM sessions WHERE id = ?" + ("" if include_trash else " AND deleted_at IS NULL")
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, (session_id,))
            row = await cur.fetchone()
            return _row_to_session(row) if row else None

    async def list_sessions(self, scope: str = "all") -> list[Session]:
        """`all`: fora da lixeira (arquivadas entram; chat, busca e retenção usam este).
        `active`: nem arquivada nem na lixeira. `archived` e `trash`: só essas."""
        where = {
            "all": "deleted_at IS NULL",
            "active": "deleted_at IS NULL AND archived_at IS NULL",
            "archived": "deleted_at IS NULL AND archived_at IS NOT NULL",
            "trash": "deleted_at IS NOT NULL",
        }[scope]
        order = "deleted_at DESC" if scope == "trash" else "started_at DESC"
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(f"SELECT * FROM sessions WHERE {where} ORDER BY {order}")
            rows = await cur.fetchall()
            return [_row_to_session(row) for row in rows]

    async def session_counts(self) -> dict[str, int]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                """
                SELECT COALESCE(SUM(deleted_at IS NULL AND archived_at IS NOT NULL), 0),
                       COALESCE(SUM(deleted_at IS NOT NULL), 0)
                FROM sessions
                """
            )
            archived, trash = await cur.fetchone()
            return {"archived": int(archived), "trash": int(trash)}

    async def set_session_archived(self, session_id: str, when: datetime | None) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "UPDATE sessions SET archived_at = ? WHERE id = ? AND deleted_at IS NULL",
                (_dump_dt(when), session_id),
            )
            await db.commit()

    async def set_session_deleted(self, session_id: str, when: datetime | None) -> None:
        """Lixeira (data) ou restaurar (None). Apagar de vez é `delete_session`."""
        async with aiosqlite.connect(self._path) as db:
            await db.execute("UPDATE sessions SET deleted_at = ? WHERE id = ?", (_dump_dt(when), session_id))
            await db.commit()

    async def update_session(self, session: Session) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                UPDATE sessions
                SET title = ?, ended_at = ?, status = ?, language = ?, capture_mode = ?, template_id = ?,
                    paused_ms = ?
                WHERE id = ? AND deleted_at IS NULL
                """,
                (
                    session.title,
                    _dump_dt(session.ended_at),
                    session.status,
                    session.language,
                    session.capture_mode,
                    session.template_id,
                    session.paused_ms,
                    session.id,
                ),
            )
            await db.commit()

    async def delete_session(self, session_id: str) -> None:
        """Apaga de vez as linhas da sessão. O .wav sai em `application.sessions.purge_session`."""
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM session_tags WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM session_participants WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM segments WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM summaries WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM segment_voices WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM session_voices WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM session_notes WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM tasks WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM advisor_comments WHERE session_id = ?", (session_id,))
            # Comentário de outra reunião que cita esta (S4): sai com a fonte.
            await db.execute("DELETE FROM advisor_comments WHERE source_session_id = ?", (session_id,))
            await db.execute(_ORPHAN_TASK_COMMENTS)
            # Tarefa de outra conversa que esta marcou ou sugeriu: fica como está, sem a origem, sem a frase
            # e sem a sugestão (sugestão sem frase não tem o que mostrar).
            await db.execute(
                "UPDATE tasks SET done_session_id = NULL, done_quote = NULL, done_suggested = 0"
                " WHERE done_session_id = ?",
                (session_id,),
            )
            await db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            await db.execute(
                "DELETE FROM document_chunks WHERE document_id IN (SELECT id FROM documents WHERE session_id = ?)",
                (session_id,),
            )
            await db.execute("DELETE FROM documents WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM mindmaps WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM session_memory WHERE session_id = ?", (session_id,))
            # Respostas do Chat que citaram esta conversa perdem a citação (título e trecho).
            await db.execute(
                """
                UPDATE chat_messages SET citations_json = (
                    SELECT json_group_array(json(value)) FROM json_each(chat_messages.citations_json)
                    WHERE json_extract(value, '$.session_id') IS NOT ?
                )
                WHERE json_valid(citations_json) AND EXISTS (
                    SELECT 1 FROM json_each(chat_messages.citations_json)
                    WHERE json_extract(value, '$.session_id') = ?
                )
                """,
                (session_id, session_id),
            )
            await db.commit()

    async def add_segment(self, segment: TranscriptSegment) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO segments (id, session_id, start_ms, end_ms, text, language, speaker_id, source,
                                      speaker_cluster, speaker_confidence, speaker_locked)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    segment.id,
                    segment.session_id,
                    segment.start_ms,
                    segment.end_ms,
                    segment.text,
                    segment.language,
                    segment.speaker_id,
                    segment.source,
                    segment.speaker_cluster,
                    segment.speaker_confidence,
                    1 if segment.speaker_locked else 0,
                ),
            )
            await db.commit()

    async def list_segments(self, session_id: str) -> list[TranscriptSegment]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM segments WHERE session_id = ? ORDER BY start_ms ASC",
                (session_id,),
            )
            rows = await cur.fetchall()
            return [_row_to_segment(row) for row in rows]

    async def search(
        self, query: str, session_id: str | None = None, session_ids: Sequence[str] | None = None
    ) -> list[TranscriptSegment]:
        """Mais relevantes primeiro (bm25). `session_ids` filtra antes do LIMIT: um escopo
        pequeno não perde seus acertos para os de outras gravações."""
        if not query.strip() or (session_ids is not None and not session_ids):
            return []
        sql = """
            SELECT segments.*
            FROM segments_fts
            JOIN segments ON segments.rowid = segments_fts.rowid
            JOIN sessions ON sessions.id = segments.session_id
            WHERE segments_fts MATCH ? AND sessions.deleted_at IS NULL
        """
        params: list[str] = [query]
        if session_id:
            sql += " AND segments.session_id = ?"
            params.append(session_id)
        if session_ids is not None:
            sql += f" AND segments.session_id IN ({','.join('?' for _ in session_ids)})"
            params.extend(session_ids)
        sql += " ORDER BY bm25(segments_fts) LIMIT 200"
        try:
            async with aiosqlite.connect(self._path) as db:
                db.row_factory = aiosqlite.Row
                cur = await db.execute(sql, params)
                rows = await cur.fetchall()
                return [_row_to_segment(row) for row in rows]
        except Exception:
            # FTS indisponível: LIKE com o primeiro termo, sem os operadores da consulta FTS.
            term = query.split(" OR ")[0].replace("*", "").replace('"', "")
            hits = await self._like_search(term, session_id)
            allowed = set(session_ids) if session_ids is not None else None
            return [item for item in hits if allowed is None or item.session_id in allowed]

    async def _like_search(self, query: str, session_id: str | None = None) -> list[TranscriptSegment]:
        sql = """
            SELECT segments.*
            FROM segments
            JOIN sessions ON sessions.id = segments.session_id
            WHERE segments.text LIKE ? AND sessions.deleted_at IS NULL
        """
        params: list[str] = [f"%{query}%"]
        if session_id:
            sql += " AND segments.session_id = ?"
            params.append(session_id)
        sql += " ORDER BY segments.start_ms ASC LIMIT 200"
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            return [_row_to_segment(row) for row in rows]

    async def save_summary(self, summary: Summary) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM summaries WHERE session_id = ?", (summary.session_id,))
            await db.execute(
                """
                INSERT INTO summaries
                (id, session_id, highlights_json, decisions_json, action_items_json, raw_text,
                 created_at, overview, topics_json, open_items_json, language, notes_markdown)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    summary.id,
                    summary.session_id,
                    json.dumps(summary.highlights, ensure_ascii=False),
                    json.dumps(summary.decisions, ensure_ascii=False),
                    json.dumps(
                        [
                            {"text": i.text, "owner": i.owner, "due": i.due}
                            for i in summary.action_items
                        ],
                        ensure_ascii=False,
                    ),
                    summary.raw_text,
                    _dump_dt(summary.created_at),
                    summary.overview,
                    json.dumps(
                        [{"title": t.title, "points": t.points} for t in summary.topics],
                        ensure_ascii=False,
                    ),
                    json.dumps(summary.open_items, ensure_ascii=False),
                    summary.language,
                    summary.notes_markdown,
                ),
            )
            await _drop_stale_minutes_quotes(db, summary.session_id, summary.notes_markdown)
            await db.commit()

    async def get_summary(self, session_id: str) -> Summary | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM summaries WHERE session_id = ? ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            )
            row = await cur.fetchone()
            return _row_to_summary(row) if row else None

    async def get_setting(self, key: str) -> str | None:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
            row = await cur.fetchone()
            stored = str(row[0]) if row else None
        if key not in SECRET_SETTING_KEYS:
            return stored
        if stored and not is_protected(stored):
            try:
                await self.set_setting(key, stored)
            except OSError as exc:
                # Cofre trancado ou negado: o app abre com a chave e tenta migrar na próxima leitura.
                log.warning("secret migration failed key=%s error=%s", key, exc)
            return stored
        # O Keychain pode esperar o usuário responder um aviso: fora do event loop.
        return await asyncio.to_thread(unprotect_setting, key, stored)

    async def set_setting(self, key: str, value: str) -> None:
        stored = value
        if key in SECRET_SETTING_KEYS:
            stored = await asyncio.to_thread(protect_setting, key, value, scope=str(self._path))
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, stored),
            )
            await db.commit()

    async def list_people(self) -> list[Person]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT id, name FROM people ORDER BY name COLLATE NOCASE ASC")
            rows = await cur.fetchall()
            return [_row_to_person(row) for row in rows]

    async def get_person(self, person_id: str) -> Person | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT id, name FROM people WHERE id = ?", (person_id,))
            row = await cur.fetchone()
            return _row_to_person(row) if row else None

    async def create_person(self, name: str) -> Person:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Nome vazio")
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, name FROM people WHERE lower(name) = lower(?)",
                (cleaned,),
            )
            existing = await cur.fetchone()
            if existing:
                return _row_to_person(existing)
            person = Person(id=new_id(), name=cleaned)
            await db.execute("INSERT INTO people (id, name) VALUES (?, ?)", (person.id, person.name))
            await db.commit()
            return person

    async def delete_person(self, person_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "UPDATE segments SET speaker_id = NULL WHERE speaker_id = ?",
                (person_id,),
            )
            await db.execute("DELETE FROM session_participants WHERE person_id = ?", (person_id,))
            await db.execute("UPDATE session_voices SET person_id = NULL WHERE person_id = ?", (person_id,))
            await db.execute("DELETE FROM voiceprints WHERE person_id = ?", (person_id,))
            await db.execute("DELETE FROM people WHERE id = ?", (person_id,))
            await db.commit()

    async def list_people_by_ids(self, person_ids: Sequence[str]) -> list[Person]:
        ids = [item for item in person_ids if item]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT id, name FROM people WHERE id IN ({placeholders})",
                ids,
            )
            rows = await cur.fetchall()
            by_id = {row["id"]: _row_to_person(row) for row in rows}
            return [by_id[item] for item in ids if item in by_id]

    async def list_session_participants(self, session_id: str) -> list[Person]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT people.id, people.name
                FROM session_participants
                JOIN people ON people.id = session_participants.person_id
                WHERE session_participants.session_id = ?
                ORDER BY people.name COLLATE NOCASE ASC
                """,
                (session_id,),
            )
            rows = await cur.fetchall()
            return [_row_to_person(row) for row in rows]

    async def set_session_participants(self, session_id: str, person_ids: Sequence[str]) -> None:
        unique: list[str] = []
        seen: set[str] = set()
        for item in person_ids:
            if not item or item in seen:
                continue
            seen.add(item)
            unique.append(item)
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM session_participants WHERE session_id = ?", (session_id,))
            await db.executemany(
                "INSERT INTO session_participants (session_id, person_id) VALUES (?, ?)",
                [(session_id, person_id) for person_id in unique],
            )
            await db.commit()

    async def get_segment(self, segment_id: str) -> TranscriptSegment | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM segments WHERE id = ?", (segment_id,))
            row = await cur.fetchone()
            return _row_to_segment(row) if row else None

    async def set_segment_speaker(self, segment_id: str, speaker_id: str | None) -> TranscriptSegment | None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "UPDATE segments SET speaker_id = ? WHERE id = ?",
                (speaker_id, segment_id),
            )
            await db.commit()
        return await self.get_segment(segment_id)

    async def save_segment(self, segment: TranscriptSegment) -> TranscriptSegment | None:
        async with aiosqlite.connect(self._path) as db:
            # Comentário que copiou esta fala sai quando o texto muda (a cópia segue a fonte).
            # Âncora (a pergunta ou a afirmação desta fala) e fonte (S4: esta fala citada em outra reunião).
            await db.execute(
                "DELETE FROM advisor_comments"
                " WHERE (dedupe_key IN ('question:' || :id, 'fact:' || :id, 'recall:' || :id,"
                "                       'outside:' || :id, 'suggestion:' || :id)"
                "        OR (source_kind = 'segment' AND source_id = :id))"
                " AND EXISTS (SELECT 1 FROM segments WHERE id = :id AND text <> :text)",
                {"id": segment.id, "text": segment.text},
            )
            await db.execute(
                """
                UPDATE segments
                SET text = ?, language = ?, speaker_id = ?, source = ?,
                    speaker_cluster = ?, speaker_confidence = ?, speaker_locked = ?
                WHERE id = ?
                """,
                (
                    segment.text,
                    segment.language,
                    segment.speaker_id,
                    segment.source,
                    segment.speaker_cluster,
                    segment.speaker_confidence,
                    1 if segment.speaker_locked else 0,
                    segment.id,
                ),
            )
            # Fala corrigida: a frase copiada dela para uma tarefa não foi mais dita. Sai, e a sugestão que
            # só tinha a frase também (como em purge_transcript). Frase que segue na fala fica.
            cur = await db.execute(
                "SELECT id, done_quote FROM tasks WHERE done_session_id = ? AND done_quote IS NOT NULL",
                (segment.session_id,),
            )
            quoted = await cur.fetchall()
            if quoted:
                cur = await db.execute(
                    "SELECT text FROM segments WHERE session_id = ? ORDER BY start_ms ASC", (segment.session_id,)
                )
                said = " ".join(" ".join(str(row[0]) for row in await cur.fetchall()).split())
                await db.executemany(
                    "UPDATE tasks SET done_quote = NULL, done_suggested = 0 WHERE id = ?",
                    [(row[0],) for row in quoted if " ".join(str(row[1]).split()) not in said],
                )
            await db.commit()
        return await self.get_segment(segment.id)

    async def save_summary_notes(self, session_id: str, notes_markdown: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "UPDATE summaries SET notes_markdown = ? WHERE session_id = ?",
                (notes_markdown, session_id),
            )
            await _drop_stale_minutes_quotes(db, session_id, notes_markdown)
            await db.commit()

    async def list_tags(self) -> list[Tag]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT id, name FROM tags ORDER BY name COLLATE NOCASE ASC")
            rows = await cur.fetchall()
            return [_row_to_tag(row) for row in rows]

    async def create_tag(self, name: str) -> Tag:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Nome vazio")
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, name FROM tags WHERE lower(name) = lower(?)",
                (cleaned,),
            )
            existing = await cur.fetchone()
            if existing:
                return _row_to_tag(existing)
            tag = Tag(id=new_id(), name=cleaned)
            await db.execute("INSERT INTO tags (id, name) VALUES (?, ?)", (tag.id, tag.name))
            await db.commit()
            return tag

    async def rename_tag(self, tag_id: str, name: str) -> Tag | None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Nome vazio")
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT id FROM tags WHERE lower(name) = lower(?) AND id != ?", (cleaned, tag_id)
            )
            if await cur.fetchone():
                raise ValueError("Já existe uma pasta com esse nome")
            cur = await db.execute("UPDATE tags SET name = ? WHERE id = ?", (cleaned, tag_id))
            await db.commit()
            if cur.rowcount == 0:
                return None
        return Tag(id=tag_id, name=cleaned)

    async def delete_tag(self, tag_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM session_tags WHERE tag_id = ?", (tag_id,))
            await db.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
            await db.commit()

    async def list_session_tags(self, session_id: str) -> list[Tag]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT tags.id, tags.name
                FROM session_tags
                JOIN tags ON tags.id = session_tags.tag_id
                WHERE session_tags.session_id = ?
                ORDER BY tags.name COLLATE NOCASE ASC
                """,
                (session_id,),
            )
            rows = await cur.fetchall()
            return [_row_to_tag(row) for row in rows]

    async def set_session_tags(self, session_id: str, tag_ids: Sequence[str]) -> list[Tag]:
        unique: list[str] = []
        for item in tag_ids:
            if item and item not in unique:
                unique.append(item)
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM session_tags WHERE session_id = ?", (session_id,))
            for tag_id in unique:
                await db.execute(
                    "INSERT OR IGNORE INTO session_tags (session_id, tag_id) VALUES (?, ?)",
                    (session_id, tag_id),
                )
            await db.commit()
        return await self.list_session_tags(session_id)

    async def tags_by_session_ids(self, session_ids: Sequence[str]) -> dict[str, list[Tag]]:
        result: dict[str, list[Tag]] = {item: [] for item in session_ids}
        ids = [item for item in session_ids if item]
        if not ids:
            return result
        placeholders = ",".join("?" for _ in ids)
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"""
                SELECT session_tags.session_id, tags.id, tags.name
                FROM session_tags
                JOIN tags ON tags.id = session_tags.tag_id
                WHERE session_tags.session_id IN ({placeholders})
                ORDER BY tags.name COLLATE NOCASE ASC
                """,
                ids,
            )
            rows = await cur.fetchall()
        for row in rows:
            result.setdefault(str(row["session_id"]), []).append(_row_to_tag(row))
        return result

    async def participant_ids_by_session(self, session_ids: Sequence[str]) -> dict[str, set[str]]:
        """Só ids de session_participants, sem junção. Sessão sem linha não vira chave. Lotes de
        PARTICIPANT_CHUNK para ficar abaixo do limite de variáveis do SQLite."""
        ids = list(dict.fromkeys(item for item in session_ids if item))
        result: dict[str, set[str]] = {}
        if not ids:
            return result
        async with aiosqlite.connect(self._path) as db:
            for start in range(0, len(ids), PARTICIPANT_CHUNK):
                chunk = ids[start:start + PARTICIPANT_CHUNK]
                cur = await db.execute(
                    "SELECT session_id, person_id FROM session_participants "
                    f"WHERE session_id IN ({','.join('?' for _ in chunk)})",
                    chunk,
                )
                for session_id, person_id in await cur.fetchall():
                    result.setdefault(str(session_id), set()).add(str(person_id))
        return result

    async def list_chats(self) -> list[Chat]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM chats ORDER BY updated_at DESC"
            )
            rows = await cur.fetchall()
            return [_row_to_chat(row) for row in rows]

    async def get_chat(self, chat_id: str) -> Chat | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM chats WHERE id = ?", (chat_id,))
            row = await cur.fetchone()
            return _row_to_chat(row) if row else None

    async def save_chat(self, chat: Chat) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO chats (id, title, created_at, updated_at, focus_session_id, scope_session_ids)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    updated_at = excluded.updated_at,
                    focus_session_id = excluded.focus_session_id,
                    scope_session_ids = excluded.scope_session_ids
                """,
                (
                    chat.id,
                    chat.title,
                    _dump_dt(chat.created_at),
                    _dump_dt(chat.updated_at),
                    chat.focus_session_id,
                    json.dumps(list(chat.scope_session_ids)),
                ),
            )
            await db.commit()

    async def delete_chat(self, chat_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
            await db.execute("DELETE FROM chat_images WHERE chat_id = ?", (chat_id,))
            await db.execute(
                "DELETE FROM document_chunks WHERE document_id IN (SELECT id FROM documents WHERE chat_id = ?)",
                (chat_id,),
            )
            await db.execute(_FORGET_DOCUMENT_QUOTES + "(SELECT id FROM documents WHERE chat_id = ?)", (chat_id,))
            await db.execute("DELETE FROM documents WHERE chat_id = ?", (chat_id,))
            await db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
            await db.commit()

    async def list_chat_messages(self, chat_id: str) -> list[ChatMessage]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM chat_messages WHERE chat_id = ? ORDER BY created_at ASC",
                (chat_id,),
            )
            rows = await cur.fetchall()
            messages = [_row_to_chat_message(row) for row in rows]
            cur = await db.execute(
                "SELECT id, message_id, chat_id, name, mime, size FROM chat_images WHERE chat_id = ? ORDER BY created_at ASC",
                (chat_id,),
            )
            by_message: dict[str, list[ChatImage]] = {}
            for row in await cur.fetchall():
                by_message.setdefault(row["message_id"], []).append(
                    ChatImage(
                        id=row["id"],
                        message_id=row["message_id"],
                        chat_id=row["chat_id"],
                        name=row["name"],
                        mime=row["mime"],
                        size=int(row["size"] or 0),
                    )
                )
            return [
                replace(item, images=by_message[item.id]) if item.id in by_message else item
                for item in messages
            ]

    async def get_chat_message(self, chat_id: str, message_id: str) -> ChatMessage | None:
        for item in await self.list_chat_messages(chat_id):
            if item.id == message_id:
                return item
        return None

    async def save_chat_images(self, images: list[tuple[ChatImage, bytes]]) -> None:
        if not images:
            return
        now = _dump_dt(datetime.now(tz=UTC))
        async with aiosqlite.connect(self._path) as db:
            await db.executemany(
                "INSERT INTO chat_images (id, message_id, chat_id, name, mime, size, data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(img.id, img.message_id, img.chat_id, img.name, img.mime, len(data), data, now) for img, data in images],
            )
            await db.commit()

    async def get_chat_image(self, image_id: str) -> tuple[ChatImage, bytes] | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM chat_images WHERE id = ?", (image_id,))
            row = await cur.fetchone()
            if row is None:
                return None
            image = ChatImage(
                id=row["id"],
                message_id=row["message_id"],
                chat_id=row["chat_id"],
                name=row["name"],
                mime=row["mime"],
                size=int(row["size"] or 0),
            )
            return image, bytes(row["data"])

    async def list_session_ids_for_person(self, person_id: str) -> list[str]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT session_id FROM session_participants WHERE person_id = ?", (person_id,)
            )
            return [str(row[0]) for row in await cur.fetchall()]

    async def list_session_ids_for_tag(self, tag_id: str) -> list[str]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("SELECT session_id FROM session_tags WHERE tag_id = ?", (tag_id,))
            return [str(row[0]) for row in await cur.fetchall()]

    async def add_chat_message(self, message: ChatMessage) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO chat_messages (id, chat_id, role, content, citations_json, created_at, style, interrupted)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message.id,
                    message.chat_id,
                    message.role,
                    message.content,
                    json.dumps(
                        [
                            {
                                "session_id": item.session_id,
                                "session_title": item.session_title,
                                "segment_id": item.segment_id,
                                "start_ms": item.start_ms,
                                "excerpt": item.excerpt,
                                "document_id": item.document_id,
                                "document_name": item.document_name,
                                "page": item.page,
                            }
                            for item in message.citations
                        ],
                        ensure_ascii=False,
                    ),
                    _dump_dt(message.created_at),
                    message.style,
                    int(message.interrupted),
                ),
            )
            await db.commit()

    async def get_segments_by_ids(self, ids: Sequence[str]) -> list[TranscriptSegment]:
        wanted = [item for item in ids if item]
        if not wanted:
            return []
        placeholders = ",".join("?" for _ in wanted)
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                f"SELECT * FROM segments WHERE id IN ({placeholders})",
                wanted,
            )
            rows = await cur.fetchall()
            mapped = [_row_to_segment(row) for row in rows]
            by_id = {item.id: item for item in mapped}
            return [by_id[item] for item in wanted if item in by_id]

    # --- Conselheiro --------------------------------------------------------

    async def add_advisor_comment(self, comment: AdvisorComment, *, source_text: str | None = None) -> bool:
        """True quando gravou; False quando a chave já existe na sessão. Erros com texto fixo (sem fala)."""
        if comment.kind not in ADVISOR_STORED_KINDS:
            raise ValueError("advisor kind")
        if comment.origin not in ADVISOR_ORIGINS:
            raise ValueError("advisor origin")
        document = comment.source_kind == "document"
        if comment.source_kind is not None and (
            comment.source_kind not in ADVISOR_SOURCE_KINDS
            or (comment.source_kind == "web" and not comment.source_url)
            # Documento é sempre desta gravação: fica na exportação e sai com ela.
            or (document and (comment.source_session_id != comment.session_id or not comment.source_id))
            or (comment.source_kind not in ("web", "document")
                and (not comment.source_session_id or source_text is None))
        ):
            raise ValueError("advisor source")
        # Cópia segue a fonte, no mesmo SQL do insert; source_text nunca vai para coluna. Sem source_kind:
        # `task` e `question` só entram se a tarefa (ainda aberta) ou a fala tem hoje o mesmo texto lido. Com
        # fonte de registro: a conversa de origem existe fora da lixeira e o texto lido é o de hoje. Com
        # documento: ele existe e é desta gravação ou de um chat focado nela (sem comparar texto).
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                """
                INSERT OR IGNORE INTO advisor_comments
                    (id, session_id, at_ms, seek_ms, kind, text, dedupe_key, origin, worded, created_at,
                     source_kind, source_session_id, source_id, source_ms, source_url, quote)
                SELECT :id, :session_id, :at_ms, :seek_ms, :kind, :text, :key, :origin, :worded, :created_at,
                       :source_kind, :source_session_id, :source_id, :source_ms, :source_url, :quote
                WHERE CASE
                    WHEN :source_kind = 'web' THEN 1
                    WHEN :source_kind = 'document' THEN
                        EXISTS (SELECT 1 FROM documents WHERE id = :source_id
                                AND (session_id = :source_session_id
                                     OR chat_id IN (SELECT id FROM chats WHERE focus_session_id = :source_session_id)))
                    WHEN :source_kind IS NOT NULL THEN
                        EXISTS (SELECT 1 FROM sessions WHERE id = :source_session_id AND deleted_at IS NULL)
                        AND CASE :source_kind
                            WHEN 'segment' THEN EXISTS (SELECT 1 FROM segments WHERE id = :source_id
                                                        AND session_id = :source_session_id AND text = :source_text)
                            WHEN 'task' THEN EXISTS (SELECT 1 FROM tasks WHERE id = :source_id
                                                     AND session_id = :source_session_id AND text = :source_text)
                            ELSE EXISTS (SELECT 1 FROM summaries WHERE session_id = :source_session_id
                                         AND notes_markdown = :source_text)
                            END
                    WHEN :source_text IS NULL THEN 1
                    WHEN :kind = 'task' THEN EXISTS (SELECT 1 FROM tasks
                                                     WHERE id = substr(:key, 6) AND text = :source_text AND done = 0)
                    WHEN :kind = 'question' THEN EXISTS (SELECT 1 FROM segments
                                                         WHERE id = substr(:key, 10) AND text = :source_text)
                    ELSE 1 END
                """,
                {
                    "id": comment.id, "session_id": comment.session_id, "at_ms": comment.at_ms,
                    "seek_ms": comment.seek_ms, "kind": comment.kind, "text": comment.text[:ADVISOR_TEXT_MAX],
                    "key": comment.dedupe_key, "origin": comment.origin, "worded": 1 if comment.worded else 0,
                    "created_at": _dump_dt(comment.created_at), "source_kind": comment.source_kind,
                    "source_session_id": comment.source_session_id, "source_id": comment.source_id,
                    "source_ms": comment.source_ms, "source_url": comment.source_url,
                    "quote": comment.quote[:ADVISOR_DOC_QUOTE_MAX] if document and comment.quote else comment.quote,
                    "source_text": source_text,
                },
            )
            await db.commit()
            return cur.rowcount > 0

    async def list_advisor_comments(self, session_id: str) -> list[AdvisorComment]:
        """Leitura de saída (tela, hello, exportação, evento): junta título e início da conversa de origem (ou o
        nome do documento, sem data; documento apagado: título nulo) e esconde o comentário cuja origem está na
        lixeira (volta quando ela é restaurada)."""
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT c.*,
                       CASE WHEN c.source_kind = 'document' THEN doc.name ELSE src.title END AS source_title,
                       CASE WHEN c.source_kind = 'document' THEN NULL ELSE src.started_at END AS source_started_at
                FROM advisor_comments c LEFT JOIN sessions src ON src.id = c.source_session_id
                LEFT JOIN documents doc ON c.source_kind = 'document' AND doc.id = c.source_id
                WHERE c.session_id = ?
                  AND (c.source_session_id IS NULL OR (src.id IS NOT NULL AND src.deleted_at IS NULL))
                ORDER BY c.at_ms ASC, c.created_at ASC
                """,
                (session_id,),
            )
            rows = await cur.fetchall()
        return [_row_to_advisor(row) for row in rows]

    async def list_minutes(self) -> list[tuple[str, str, list[str]]]:
        """(sessão, notes_markdown, decisões) da ata mais recente de cada conversa fora da lixeira."""
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                """
                SELECT s.session_id, s.notes_markdown, s.decisions_json FROM summaries s
                JOIN sessions ON sessions.id = s.session_id AND sessions.deleted_at IS NULL
                WHERE s.notes_markdown IS NOT NULL AND s.notes_markdown != ''
                  AND s.created_at = (SELECT MAX(created_at) FROM summaries WHERE session_id = s.session_id)
                ORDER BY s.created_at DESC
                """
            )
            rows = await cur.fetchall()
        out = []
        for session_id, notes, decisions_json in rows:
            try:
                decisions = json.loads(decisions_json or "[]")
            except ValueError:
                decisions = []
            out.append((session_id, notes, [str(item) for item in decisions] if isinstance(decisions, list) else []))
        return out

    async def list_advisor_history(self, session_id: str) -> list[AdvisorComment]:
        """Todas as linhas da sessão, sem filtro de fonte: teto, intervalo e chave repetida contam daqui."""
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM advisor_comments WHERE session_id = ? ORDER BY at_ms ASC, created_at ASC",
                (session_id,),
            )
            rows = await cur.fetchall()
        return [_row_to_advisor(row) for row in rows]

    async def delete_advisor_comment(self, session_id: str, comment_id: str) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "DELETE FROM advisor_comments WHERE id = ? AND session_id = ?", (comment_id, session_id)
            )
            await db.commit()
            return cur.rowcount > 0

    async def set_advisor_relevance(self, session_id: str, comment_id: str, relevant: bool | None) -> bool:
        """Sim (True), Não (False) ou desfaz (None). True quando a linha existe nesta sessão."""
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "UPDATE advisor_comments SET relevant = ? WHERE id = ? AND session_id = ?",
                (None if relevant is None else int(relevant), comment_id, session_id),
            )
            await db.commit()
            return cur.rowcount > 0

    async def clear_advisor_feedback(self) -> int:
        """Apaga só as respostas; os comentários ficam. Devolve quantas respostas saíram."""
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("UPDATE advisor_comments SET relevant = NULL WHERE relevant IS NOT NULL")
            await db.commit()
            return cur.rowcount

    async def list_advisor_feedback(self, limit: int = 200) -> list[AdvisorComment]:
        """Linhas respondidas de todas as reuniões, mais nova primeiro. Some quando a própria reunião ou a
        citada está na lixeira (volta com a restauração)."""
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                """
                SELECT c.* FROM advisor_comments c
                JOIN sessions own ON own.id = c.session_id AND own.deleted_at IS NULL
                LEFT JOIN sessions src ON src.id = c.source_session_id
                WHERE c.relevant IS NOT NULL
                  AND (c.source_session_id IS NULL OR (src.id IS NOT NULL AND src.deleted_at IS NULL))
                ORDER BY c.created_at DESC, c.id DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cur.fetchall()
        return [_row_to_advisor(row) for row in rows]

    # --- Notas do usuário ----------------------------------------------------

    async def add_user_note(self, note: UserNote) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "INSERT INTO session_notes (id, session_id, at_ms, text, created_at, kind) VALUES (?, ?, ?, ?, ?, ?)",
                (note.id, note.session_id, note.at_ms, note.text, _dump_dt(note.created_at), note.kind),
            )
            await db.commit()

    async def list_user_notes(self, session_id: str) -> list[UserNote]:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM session_notes WHERE session_id = ? ORDER BY at_ms ASC, created_at ASC",
                (session_id,),
            )
            rows = await cur.fetchall()
        return [
            UserNote(
                id=row["id"],
                session_id=row["session_id"],
                at_ms=int(row["at_ms"]),
                text=row["text"],
                created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
                kind=row["kind"] if "kind" in row.keys() else None,
                ai_context=row["ai_context"] if "ai_context" in row.keys() else None,
            )
            for row in rows
        ]

    async def set_note_context(self, session_id: str, note_id: str, context: str | None) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "UPDATE session_notes SET ai_context = ? WHERE id = ? AND session_id = ?",
                (context, note_id, session_id),
            )
            await db.commit()

    async def update_user_note(
        self,
        session_id: str,
        note_id: str,
        text: str | None = None,
        *,
        kind: str | None = None,
        set_kind: bool = False,
    ) -> bool:
        sets: list[str] = []
        params: list[object] = []
        if text is not None:
            sets.append("text = ?")
            params.append(text)
        if set_kind:
            sets.append("kind = ?")
            params.append(kind)
        if not sets:
            async with aiosqlite.connect(self._path) as db:
                cur = await db.execute(
                    "SELECT 1 FROM session_notes WHERE id = ? AND session_id = ?", (note_id, session_id)
                )
                return await cur.fetchone() is not None
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                f"UPDATE session_notes SET {', '.join(sets)} WHERE id = ? AND session_id = ?",
                (*params, note_id, session_id),
            )
            await db.commit()
            return cur.rowcount > 0

    async def get_user_note(self, session_id: str, note_id: str) -> UserNote | None:
        for note in await self.list_user_notes(session_id):
            if note.id == note_id:
                return note
        return None

    async def delete_user_note(self, session_id: str, note_id: str) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "DELETE FROM session_notes WHERE id = ? AND session_id = ?", (note_id, session_id)
            )
            await db.commit()
            return cur.rowcount > 0

    # --- Templates e receitas -------------------------------------------------

    async def list_templates(self, kind: str | None = None) -> list[NoteTemplate]:
        sql = "SELECT * FROM templates"
        params: list[str] = []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind)
        sql += " ORDER BY builtin DESC, position ASC, name COLLATE NOCASE ASC"
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
        return [_row_to_template(row) for row in rows]

    async def get_template(self, template_id: str) -> NoteTemplate | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM templates WHERE id = ?", (template_id,))
            row = await cur.fetchone()
        return _row_to_template(row) if row else None

    async def save_template(self, template: NoteTemplate) -> NoteTemplate:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO templates (id, kind, name, body, capture_mode, builtin, position, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kind = excluded.kind, name = excluded.name, body = excluded.body,
                    capture_mode = excluded.capture_mode, builtin = excluded.builtin,
                    position = excluded.position
                """,
                (
                    template.id,
                    template.kind,
                    template.name,
                    template.body,
                    template.capture_mode,
                    1 if template.builtin else 0,
                    template.position,
                    _dump_dt(datetime.now(tz=UTC)),
                ),
            )
            await db.commit()
        return template

    async def delete_template(self, template_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM templates WHERE id = ? AND builtin = 0", (template_id,))
            await db.execute("UPDATE sessions SET template_id = NULL WHERE template_id = ?", (template_id,))
            await db.commit()

    # --- Central de tarefas -------------------------------------------------

    async def searchable_texts(self) -> tuple[list[tuple[str, str, int, str, str | None]], list[tuple[str, str]]]:
        """Anotações (id, sessão, ms, texto, tipo) e a ata mais recente de cada sessão (sessão, markdown)."""
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT id, session_id, at_ms, text, kind FROM session_notes ORDER BY created_at DESC"
            )
            notes = [(row[0], row[1], int(row[2]), row[3], row[4]) for row in await cur.fetchall()]
            cur = await db.execute(
                """
                SELECT s.session_id, s.notes_markdown FROM summaries s
                WHERE s.notes_markdown IS NOT NULL AND s.notes_markdown != ''
                  AND s.created_at = (SELECT MAX(created_at) FROM summaries WHERE session_id = s.session_id)
                ORDER BY s.created_at DESC
                """
            )
            summaries = [(row[0], row[1]) for row in await cur.fetchall()]
        return notes, summaries

    async def list_tasks(self, *, session_id: str | None = None) -> list[TaskItem]:
        sql = "SELECT * FROM tasks"
        params: list[str] = []
        if session_id:
            sql += " WHERE session_id = ?"
            params.append(session_id)
        sql += " ORDER BY done ASC, created_at DESC"
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
        return [_row_to_task(row) for row in rows]

    async def get_task(self, task_id: str) -> TaskItem | None:
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
            row = await cur.fetchone()
        return _row_to_task(row) if row else None

    async def save_task(self, task: TaskItem) -> TaskItem:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                "DELETE FROM advisor_comments"
                " WHERE (dedupe_key = 'task:' || :id OR (source_kind = 'task' AND source_id = :id))"
                " AND EXISTS (SELECT 1 FROM tasks WHERE id = :id AND text <> :text)",
                {"id": task.id, "text": task.text},
            )
            await db.execute(
                """
                INSERT INTO tasks (id, session_id, text, owner, due, done, done_at, origin, created_at,
                                   done_auto, done_session_id, done_quote, auto_reopened, done_suggested)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    text = excluded.text, owner = excluded.owner, due = excluded.due,
                    done = excluded.done, done_at = excluded.done_at,
                    done_auto = excluded.done_auto, done_session_id = excluded.done_session_id,
                    done_quote = excluded.done_quote, auto_reopened = excluded.auto_reopened,
                    done_suggested = excluded.done_suggested
                """,
                (
                    task.id,
                    task.session_id,
                    task.text,
                    task.owner,
                    task.due,
                    1 if task.done else 0,
                    _dump_dt(task.done_at),
                    task.origin,
                    _dump_dt(task.created_at),
                    1 if task.done_auto else 0,
                    task.done_session_id,
                    task.done_quote[:240] if task.done_quote else None,
                    1 if task.auto_reopened else 0,
                    1 if task.done_suggested else 0,
                ),
            )
            await db.commit()
        return task

    async def delete_task(self, task_id: str) -> bool:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            removed = cur.rowcount > 0
            await db.execute(_ORPHAN_TASK_COMMENTS)
            await db.commit()
            return removed

    async def delete_session_tasks(self, session_id: str, *, origin: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM tasks WHERE session_id = ? AND origin = ?", (session_id, origin))
            await db.execute(_ORPHAN_TASK_COMMENTS)
            await db.commit()

    async def sessions_with_summary(self) -> list[str]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("SELECT DISTINCT session_id FROM summaries")
            return [str(row[0]) for row in await cur.fetchall()]

    # --- Retenção -------------------------------------------------------------

    async def purge_transcript(self, session_id: str) -> None:
        """Apaga a fala e as vozes da sessão; ata, notas e tarefas ficam."""
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM segments WHERE session_id = ?", (session_id,))
            await db.execute("DELETE FROM segment_voices WHERE session_id = ?", (session_id,))
            # O comentário do Conselheiro cita a fala: sai com ela.
            await db.execute("DELETE FROM advisor_comments WHERE session_id = ?", (session_id,))
            await db.execute(
                "DELETE FROM advisor_comments WHERE source_kind = 'segment' AND source_session_id = ?", (session_id,)
            )
            # A frase copiada da fala sai junto com a fala, e a sugestão que só tinha a frase também.
            await db.execute(
                "UPDATE tasks SET done_quote = NULL, done_suggested = 0 WHERE done_session_id = ?", (session_id,)
            )
            await db.execute(
                "UPDATE sessions SET transcript_purged_at = ? WHERE id = ?",
                (_dump_dt(datetime.now(tz=UTC)), session_id),
            )
            await db.commit()

    # --- Documentos do chat ------------------------------------------------

    async def save_document(self, document: ChatDocument, chunks: Sequence[DocumentChunk]) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO documents (id, chat_id, session_id, name, kind, size, pages, chunks, chars, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.id,
                    document.chat_id,
                    document.session_id,
                    document.name,
                    document.kind,
                    document.size,
                    document.pages,
                    document.chunks,
                    document.chars,
                    _dump_dt(document.created_at),
                ),
            )
            await db.executemany(
                "INSERT INTO document_chunks (document_id, ord, page, text) VALUES (?, ?, ?, ?)",
                [(chunk.document_id, chunk.ord, chunk.page, chunk.text) for chunk in chunks],
            )
            await db.commit()

    async def list_documents(
        self,
        *,
        chat_id: str | None = None,
        ids: Sequence[str] | None = None,
        session_id: str | None = None,
    ) -> list[ChatDocument]:
        sql = "SELECT * FROM documents"
        params: list[str] = []
        if ids is not None:
            if not ids:
                return []
            sql += f" WHERE id IN ({','.join('?' for _ in ids)})"
            params.extend(ids)
        elif chat_id is not None:
            sql += " WHERE chat_id = ?"
            params.append(chat_id)
        elif session_id is not None:
            sql += " WHERE session_id = ?"
            params.append(session_id)
        sql += " ORDER BY created_at ASC"
        async with aiosqlite.connect(self._path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
        return [_row_to_document(row) for row in rows]

    async def attach_documents(self, chat_id: str, ids: Sequence[str]) -> None:
        if not ids:
            return
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                f"UPDATE documents SET chat_id = ? WHERE chat_id IS NULL AND id IN ({','.join('?' for _ in ids)})",
                [chat_id, *ids],
            )
            await db.commit()

    async def detach_documents(self, chat_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("UPDATE documents SET chat_id = NULL WHERE chat_id = ?", (chat_id,))
            await db.commit()

    async def delete_document(self, document_id: str) -> bool:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM document_chunks WHERE document_id = ?", (document_id,))
            await db.execute(_FORGET_DOCUMENT_QUOTES + "(?)", (document_id,))
            cur = await db.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            await db.commit()
            return cur.rowcount > 0

    async def search_document_chunks(
        self, document_ids: Sequence[str], fts_query: str, limit: int = 8
    ) -> list[DocumentChunk]:
        if not document_ids or not fts_query.strip():
            return []
        marks = ",".join("?" for _ in document_ids)
        sql = f"""
            SELECT c.document_id, c.ord, c.page, c.text
            FROM document_chunks_fts f
            JOIN document_chunks c ON c.rowid = f.rowid
            WHERE document_chunks_fts MATCH ? AND c.document_id IN ({marks})
            ORDER BY bm25(document_chunks_fts)
            LIMIT ?
        """
        async with aiosqlite.connect(self._path) as db:
            try:
                cur = await db.execute(sql, [fts_query, *document_ids, limit])
            except aiosqlite.OperationalError:
                return []
            rows = await cur.fetchall()
        return [DocumentChunk(document_id=row[0], ord=int(row[1]), page=row[2], text=row[3]) for row in rows]

    async def first_document_chunks(self, document_id: str, limit: int) -> list[DocumentChunk]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT document_id, ord, page, text FROM document_chunks WHERE document_id = ? ORDER BY ord LIMIT ?",
                (document_id, limit),
            )
            rows = await cur.fetchall()
        return [DocumentChunk(document_id=row[0], ord=int(row[1]), page=row[2], text=row[3]) for row in rows]

    # --- Motor de voz -----------------------------------------------------

    async def save_segment_voice(
        self,
        segment_id: str,
        session_id: str,
        *,
        dim: int,
        embedding: bytes,
        frames: bytes,
        frame_count: int,
    ) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO segment_voices (segment_id, session_id, dim, embedding, frames, frame_count)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(segment_id) DO UPDATE SET
                    dim = excluded.dim, embedding = excluded.embedding,
                    frames = excluded.frames, frame_count = excluded.frame_count
                """,
                (segment_id, session_id, dim, embedding, frames, frame_count),
            )
            await db.commit()

    async def list_segment_voices(self, session_id: str) -> list[tuple[str, int, bytes, bytes, int]]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                """
                SELECT segment_voices.segment_id, segment_voices.dim, segment_voices.embedding,
                       segment_voices.frames, segment_voices.frame_count
                FROM segment_voices
                JOIN segments ON segments.id = segment_voices.segment_id
                WHERE segment_voices.session_id = ?
                ORDER BY segments.start_ms ASC
                """,
                (session_id,),
            )
            rows = await cur.fetchall()
        return [(str(r[0]), int(r[1]), bytes(r[2]), bytes(r[3]), int(r[4])) for r in rows]

    async def update_segment_voices(
        self,
        rows: Sequence[tuple[str, str | None, float | None, str | None]],
    ) -> None:
        """(segment_id, voz, confiança, pessoa). Trecho travado mantém a pessoa."""
        if not rows:
            return
        async with aiosqlite.connect(self._path) as db:
            await db.executemany(
                """
                UPDATE segments
                SET speaker_cluster = ?,
                    speaker_confidence = ?,
                    speaker_id = CASE WHEN speaker_locked = 1 THEN speaker_id ELSE ? END
                WHERE id = ?
                """,
                [(cluster, confidence, person, segment_id) for segment_id, cluster, confidence, person in rows],
            )
            await db.commit()

    async def assign_cluster_person(self, session_id: str, cluster: str, person_id: str | None) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO session_voices (session_id, cluster, person_id) VALUES (?, ?, ?)
                ON CONFLICT(session_id, cluster) DO UPDATE SET person_id = excluded.person_id
                """,
                (session_id, cluster, person_id),
            )
            await db.execute(
                """
                UPDATE segments SET speaker_id = ?
                WHERE session_id = ? AND speaker_cluster = ? AND speaker_locked = 0
                """,
                (person_id, session_id, cluster),
            )
            await db.commit()

    async def list_session_voices(self, session_id: str) -> dict[str, str | None]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT cluster, person_id FROM session_voices WHERE session_id = ?",
                (session_id,),
            )
            rows = await cur.fetchall()
        return {str(r[0]): (str(r[1]) if r[1] else None) for r in rows}

    async def replace_session_voices(self, session_id: str, links: dict[str, str | None]) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM session_voices WHERE session_id = ?", (session_id,))
            await db.executemany(
                "INSERT INTO session_voices (session_id, cluster, person_id) VALUES (?, ?, ?)",
                [(session_id, cluster, person) for cluster, person in links.items()],
            )
            await db.commit()

    async def list_voiceprints(self, model: str) -> dict[str, tuple[int, bytes, int]]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT person_id, dim, embedding, samples FROM voiceprints WHERE model = ?",
                (model,),
            )
            rows = await cur.fetchall()
        return {str(r[0]): (int(r[1]), bytes(r[2]), int(r[3])) for r in rows}

    async def voiceprint_people(self) -> set[str]:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute("SELECT person_id FROM voiceprints")
            rows = await cur.fetchall()
        return {str(r[0]) for r in rows}

    async def save_voiceprint(self, person_id: str, *, model: str, dim: int, embedding: bytes, samples: int) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO voiceprints (person_id, model, dim, embedding, samples, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(person_id) DO UPDATE SET
                    model = excluded.model, dim = excluded.dim, embedding = excluded.embedding,
                    samples = excluded.samples, updated_at = excluded.updated_at
                """,
                (person_id, model, dim, embedding, samples, _dump_dt(datetime.now(tz=UTC))),
            )
            await db.commit()

    async def delete_voiceprint(self, person_id: str) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute("DELETE FROM voiceprints WHERE person_id = ?", (person_id,))
            await db.commit()

    # ----------------------------------------------------------- mapa mental

    async def get_mindmap(self, session_id: str):
        from app.application.mindmap import MindMapRecord, loads

        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT origin, summary_id, payload_json, updated_at FROM mindmaps WHERE session_id = ?",
                (session_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return MindMapRecord(
            session_id=session_id,
            origin=str(row[0] or "auto"),
            summary_id=row[1],
            data=loads(str(row[2] or "{}")),
            updated_at=_parse_dt(row[3]) or datetime.now(tz=UTC),
        )

    async def save_mindmap(self, record) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO mindmaps (session_id, origin, summary_id, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    origin = excluded.origin,
                    summary_id = excluded.summary_id,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (
                    record.session_id,
                    record.origin,
                    record.summary_id,
                    json.dumps(record.data, ensure_ascii=False),
                    _dump_dt(record.updated_at),
                ),
            )
            await db.commit()

    # --------------------------------------------------------- memória da série

    async def get_memory(self, session_id: str) -> tuple[str, str, datetime | None] | None:
        async with aiosqlite.connect(self._path) as db:
            cur = await db.execute(
                "SELECT fingerprint, payload_json, created_at FROM session_memory WHERE session_id = ?",
                (session_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return str(row[0]), str(row[1]), _parse_dt(row[2])

    async def save_memory(self, session_id: str, fingerprint: str, payload_json: str, created_at: datetime) -> None:
        async with aiosqlite.connect(self._path) as db:
            await db.execute(
                """
                INSERT INTO session_memory (session_id, fingerprint, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    fingerprint = excluded.fingerprint,
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (session_id, fingerprint, payload_json, _dump_dt(created_at)),
            )
            await db.commit()

# Documento apagado: o comentário que o cita fica (a tela mostra a fonte como removida), sem o trecho copiado.
_FORGET_DOCUMENT_QUOTES = "UPDATE advisor_comments SET quote = NULL WHERE source_kind = 'document' AND source_id IN "

# Comentário "task" cuja tarefa não existe mais. ponytail: varre todas as linhas kind = 'task' (dezenas);
# índice em dedupe_key se um perfil mostrar.
_ORPHAN_TASK_COMMENTS = (
    "DELETE FROM advisor_comments WHERE (kind = 'task' AND substr(dedupe_key, 6) NOT IN (SELECT id FROM tasks))"
    " OR (source_kind = 'task' AND source_id NOT IN (SELECT id FROM tasks))"
)


async def _drop_stale_minutes_quotes(db: aiosqlite.Connection, session_id: str, notes_markdown: str) -> None:
    """Ata salva: sai o comentário cuja linha citada não está mais no texto limpo (a cópia segue a fonte)."""
    await db.execute(
        "DELETE FROM advisor_comments WHERE source_session_id = ? AND source_kind IN ('decision', 'minutes')"
        " AND instr(?, quote) = 0",
        (session_id, clean_text(notes_markdown or "")),
    )


def _row_to_advisor(row: aiosqlite.Row) -> AdvisorComment:
    return AdvisorComment(
        id=row["id"],
        session_id=row["session_id"],
        at_ms=int(row["at_ms"]),
        kind=row["kind"],
        text=row["text"],
        dedupe_key=row["dedupe_key"],
        origin=row["origin"],
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        seek_ms=row["seek_ms"],
        worded=bool(row["worded"]),
        source_kind=row["source_kind"],
        source_session_id=row["source_session_id"],
        source_id=row["source_id"],
        source_ms=row["source_ms"],
        source_url=row["source_url"],
        quote=row["quote"],
        source_title=_column(row, "source_title"),
        source_started_at=_parse_dt(_column(row, "source_started_at")),
        relevant={"1": True, "0": False}.get(_column(row, "relevant")),
    )


def new_id() -> str:
    return str(uuid4())


def _row_to_session(row: aiosqlite.Row) -> Session:
    keys = row.keys()
    mode = row["capture_mode"] if "capture_mode" in keys and row["capture_mode"] else "meeting"
    if mode not in {"dictation", "lecture", "meeting"}:
        mode = "meeting"
    return Session(
        id=row["id"],
        title=row["title"],
        started_at=_parse_dt(row["started_at"]) or datetime.now(tz=UTC),
        ended_at=_parse_dt(row["ended_at"]),
        status=row["status"],
        language=row["language"],
        capture_mode=mode,
        template_id=row["template_id"] if "template_id" in keys else None,
        transcript_purged_at=_parse_dt(row["transcript_purged_at"]) if "transcript_purged_at" in keys else None,
        archived_at=_parse_dt(row["archived_at"]) if "archived_at" in keys else None,
        deleted_at=_parse_dt(row["deleted_at"]) if "deleted_at" in keys else None,
        paused_ms=int(row["paused_ms"] or 0) if "paused_ms" in keys else 0,
    )


def _row_to_segment(row: aiosqlite.Row) -> TranscriptSegment:
    keys = row.keys()
    return TranscriptSegment(
        id=row["id"],
        session_id=row["session_id"],
        start_ms=int(row["start_ms"]),
        end_ms=int(row["end_ms"]),
        text=row["text"],
        language=row["language"],
        speaker_id=row["speaker_id"] if "speaker_id" in keys else None,
        source=row["source"] if "source" in keys else None,
        speaker_cluster=row["speaker_cluster"] if "speaker_cluster" in keys else None,
        speaker_confidence=(
            float(row["speaker_confidence"])
            if "speaker_confidence" in keys and row["speaker_confidence"] is not None
            else None
        ),
        speaker_locked=bool(row["speaker_locked"]) if "speaker_locked" in keys else False,
    )


def _row_to_template(row: aiosqlite.Row) -> NoteTemplate:
    kind = row["kind"] if row["kind"] in {"note", "recipe"} else "note"
    return NoteTemplate(
        id=row["id"],
        kind=kind,
        name=row["name"],
        body=row["body"],
        capture_mode=row["capture_mode"],
        builtin=bool(row["builtin"]),
        position=int(row["position"] or 0),
    )


def _row_to_document(row: aiosqlite.Row) -> ChatDocument:
    return ChatDocument(
        id=row["id"],
        chat_id=row["chat_id"],
        name=row["name"],
        kind=row["kind"],
        size=int(row["size"] or 0),
        pages=int(row["pages"] or 0),
        chunks=int(row["chunks"] or 0),
        chars=int(row["chars"] or 0),
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        session_id=_column(row, "session_id"),
    )


def _row_to_task(row: aiosqlite.Row) -> TaskItem:
    origin = row["origin"] if row["origin"] in {"ai", "manual"} else "ai"
    return TaskItem(
        id=row["id"],
        session_id=row["session_id"],
        text=row["text"],
        owner=row["owner"],
        due=row["due"],
        done=bool(row["done"]),
        done_at=_parse_dt(row["done_at"]),
        origin=origin,
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        done_auto=bool(row["done_auto"]),
        done_session_id=row["done_session_id"],
        done_quote=row["done_quote"],
        auto_reopened=bool(row["auto_reopened"]),
        done_suggested=bool(row["done_suggested"]),
    )


def _row_to_person(row: aiosqlite.Row) -> Person:
    return Person(id=row["id"], name=row["name"])


def _row_to_tag(row: aiosqlite.Row) -> Tag:
    return Tag(id=row["id"], name=row["name"])


def _row_to_chat(row: aiosqlite.Row) -> Chat:
    return Chat(
        id=row["id"],
        title=row["title"],
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        updated_at=_parse_dt(row["updated_at"]) or datetime.now(tz=UTC),
        focus_session_id=row["focus_session_id"] or None,
        scope_session_ids=_scope_ids(row["scope_session_ids"] if "scope_session_ids" in row.keys() else None),
    )


def _scope_ids(raw: str | None) -> tuple[str, ...]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return ()
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


def _row_to_chat_message(row: aiosqlite.Row) -> ChatMessage:
    keys = row.keys()
    raw = json.loads(row["citations_json"] or "[]")
    citations: list[ChatCitation] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            session_id = str(item.get("session_id") or "")
            document_id = str(item.get("document_id") or "") or None
            if not session_id and not document_id:
                continue
            citations.append(
                ChatCitation(
                    session_id=session_id,
                    session_title=str(item.get("session_title") or ""),
                    segment_id=str(item["segment_id"]) if item.get("segment_id") else None,
                    start_ms=int(item.get("start_ms") or 0),
                    excerpt=str(item.get("excerpt") or ""),
                    document_id=document_id,
                    document_name=str(item.get("document_name") or ""),
                    page=int(item["page"]) if isinstance(item.get("page"), int) else None,
                )
            )
    role = row["role"] if row["role"] in {"user", "assistant"} else "assistant"
    return ChatMessage(
        id=row["id"],
        chat_id=row["chat_id"],
        role=role,
        content=row["content"],
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        citations=citations,
        style=(row["style"] if "style" in keys else None) or None,
        interrupted=bool(row["interrupted"]) if "interrupted" in keys else False,
    )


async def _ensure_column(db: aiosqlite.Connection, table: str, name: str, decl: str) -> None:
    cur = await db.execute(f"PRAGMA table_info({table})")
    columns = [item[1] for item in await cur.fetchall()]
    if name not in columns:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _row_to_summary(row: aiosqlite.Row) -> Summary:
    items_raw = json.loads(row["action_items_json"] or "[]")
    items = [
        ActionItem(
            text=str(item.get("text") or ""),
            owner=item.get("owner"),
            due=item.get("due"),
        )
        for item in items_raw
        if isinstance(item, dict)
    ]
    topics = [
        SummaryTopic(
            title=str(item.get("title") or ""),
            points=[str(point) for point in item.get("points") or []],
        )
        for item in json.loads(_column(row, "topics_json") or "[]")
        if isinstance(item, dict)
    ]
    return Summary(
        id=row["id"],
        session_id=row["session_id"],
        highlights=list(json.loads(row["highlights_json"] or "[]")),
        decisions=list(json.loads(row["decisions_json"] or "[]")),
        action_items=items,
        raw_text=row["raw_text"],
        created_at=_parse_dt(row["created_at"]) or datetime.now(tz=UTC),
        overview=_column(row, "overview") or "",
        topics=topics,
        open_items=list(json.loads(_column(row, "open_items_json") or "[]")),
        language=_column(row, "language"),
        notes_markdown=_column(row, "notes_markdown") or "",
    )


def _column(row: aiosqlite.Row, name: str) -> str | None:
    if name not in row.keys():
        return None
    value = row[name]
    return str(value) if value is not None else None
