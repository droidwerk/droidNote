"""Conselheiro S4, busca nos registros (spec docs/specs/advisor.md: C52). SqliteStore real num arquivo temporário."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.application.advisor_recall import AdvisorRecall
from app.domain.models import Session, Summary, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

NOTES = "## Decisões\n- **Prazo da proposta decidido para o dia 15**\n- Linha da ata sobre o prazo da proposta comercial\n"
SPOKEN = "O prazo da proposta comercial ficou mesmo para o dia 15"


class SpyStore(SqliteStore):
    queries: list[str]

    async def search(self, query, session_id=None, session_ids=None):
        self.queries.append(query)
        return await super().search(query, session_id=session_id, session_ids=session_ids)


async def _conversation(store: SqliteStore, title: str, *, days: int = 1) -> Session:
    started = datetime.now(tz=UTC) - timedelta(days=days)
    session = Session(id=new_id(), title=title, started_at=started, ended_at=started, status="stopped")
    await store.create_session(session)
    await store.save_summary(Summary(id=new_id(), session_id=session.id, highlights=[],
                                     decisions=["Prazo da proposta decidido para o dia 15"], action_items=[],
                                     raw_text="", created_at=started, notes_markdown=NOTES))
    await store.save_task(TaskItem(id=new_id(), text="Revisar o prazo da proposta", session_id=session.id,
                                   created_at=started))
    await store.add_segment(TranscriptSegment(id=new_id(), session_id=session.id, start_ms=0, end_ms=4000,
                                              text=SPOKEN, speaker_cluster="v1", source="loopback"))
    return session


async def _env(tmp_path):
    store = SpyStore(tmp_path / "db.sqlite")
    store.queries = []
    await store.initialize()
    a = await _conversation(store, "A")
    b = await _conversation(store, "B (gravando)")
    trash = await _conversation(store, "Lixeira")
    await store.set_session_deleted(trash.id, datetime.now(tz=UTC))
    archived = await _conversation(store, "Arquivada", days=40)
    await store.set_session_archived(archived.id, datetime.now(tz=UTC))
    await store.save_task(TaskItem(id=new_id(), text="Prazo da proposta digitado à mão", created_at=datetime.now(tz=UTC)))
    return store, a, b, trash, archived


async def test_c52_records_from_other_conversations(tmp_path) -> None:
    store, a, b, trash, archived = await _env(tmp_path)
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=b.id)
    found = await recall.records_for("o que ficou decidido sobre o prazo da proposta?", sources, names=[])
    by_session = {(r.kind, r.session_id) for r in found}
    assert {("decision", a.id), ("minutes", a.id), ("task", a.id), ("segment", a.id)} <= by_session
    assert ("segment", archived.id) in by_session  # arquivada entra
    assert not {sid for _, sid in by_session} & {b.id, trash.id}
    assert all(r.session_id is not None for r in found if r.kind == "task")  # tarefa sem conversa fica de fora
    raw = {r.kind: r.raw for r in found if r.session_id == a.id}
    assert raw["segment"] == SPOKEN and raw["task"] == "Revisar o prazo da proposta" and raw["decision"] == NOTES


async def test_c52_stopwords_only_and_names(tmp_path) -> None:
    store, _a, b, *_ = await _env(tmp_path)
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=b.id)
    assert not [r for r in await recall.records_for("e isso tudo aqui?", sources, names=[]) if r.kind == "segment"]
    names = ["Marina Prado"]
    store.queries.clear()
    found = await recall.records_for("o que a Marina Prado achou?", sources, names=names)
    assert not [r for r in found if r.kind == "segment"] and store.queries == []
    await recall.records_for("o que a Marina decidiu sobre o prazo da proposta?", sources, names=names)
    [query] = store.queries
    assert "prazo" in query and "marina" not in query.lower() and "prado" not in query.lower()


async def test_c52_list_minutes_one_per_conversation(tmp_path) -> None:
    store, a, b, _trash, archived = await _env(tmp_path)
    rows = await store.list_minutes()
    assert sorted(r[0] for r in rows) == sorted([a.id, b.id, archived.id])
