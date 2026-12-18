"""Conselheiro S4, busca nos registros (spec docs/specs/advisor.md: C52). SqliteStore real num arquivo temporário."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.application import advisor_recall
from app.application import advisor_rules as rules
from app.application.advisor_recall import AdvisorRecall
from app.domain.models import AdvisorComment, Session, Summary, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

NOTES = "## Decisões\n- **Prazo da proposta decidido para o dia 15**\n- Linha da ata sobre o prazo da proposta comercial\n"
SPOKEN = "O prazo da proposta comercial ficou mesmo para o dia 15"


class SpyStore(SqliteStore):
    queries: list[str]
    people_reads = 0

    async def search(self, query, session_id=None, session_ids=None):
        self.queries.append(query)
        return await super().search(query, session_id=session_id, session_ids=session_ids)

    async def participant_ids_by_session(self, session_ids):
        self.people_reads += 1
        return await super().participant_ids_by_session(session_ids)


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


# ------------------------------------------------------------------------- advisor 2.6.1 S2 (A-9, B-39) e S6 (A-43)


async def _meeting(store, title: str, *, people=(), folders=(), days: int = 1) -> Session:
    started = datetime.now(tz=UTC) - timedelta(days=days)
    session = Session(id=new_id(), title=title, started_at=started, ended_at=started, status="stopped")
    await store.create_session(session)
    await store.save_task(TaskItem(id=new_id(), text=f"Tarefa de {title}", session_id=session.id, created_at=started))
    if people:
        await store.set_session_participants(session.id, list(people))
    if folders:
        await store.set_session_tags(session.id, list(folders))
    return session


async def _people_env(tmp_path, *, self_mark: bool = True):
    store = SpyStore(tmp_path / "db.sqlite")
    store.queries = []
    await store.initialize()
    me, ana, bia, caio = [(await store.create_person(name)).id for name in ("Eu Mesmo", "Ana Lima", "Bia Reis",
                                                                           "Caio Souza")]
    if self_mark:
        await store.set_setting("self_person_id", me)
    folder = (await store.create_tag("Projeto Atlas")).id
    live = await _meeting(store, "Daily do time de produto", people=[me, ana, bia], folders=[folder], days=0)
    m = {
        "folder": await _meeting(store, "Retro trimestral", folders=[folder]),
        "series": await _meeting(store, "Daily do time de produto"),
        "two_people": await _meeting(store, "Conversa solta", people=[me, ana, bia]),
        "only_me": await _meeting(store, "Outra conversa", people=[me]),
        "voice_only": await _meeting(store, "Ana Lima falou do plano", people=[caio]),
        "all": await _meeting(store, "Daily do time de produto", people=[ana, bia], folders=[folder]),
    }
    return store, live, m, (me, ana, bia, caio)


@pytest.mark.parametrize("signal", [True, False])
async def test_a9_proximity(tmp_path, monkeypatch, signal) -> None:
    monkeypatch.setattr(advisor_recall, "RECALL_PEOPLE_SIGNAL", signal)
    store, live, m, ids = await _people_env(tmp_path)
    sources = await AdvisorRecall(store).load(exclude=live.id)
    near = {name: sources.proximity[s.id] for name, s in m.items()}
    people = 1 if signal else 0
    assert near == {"folder": 2, "series": 1, "two_people": people, "only_me": 0, "voice_only": 0,
                    "all": 3 + people}
    assert max(sources.proximity.values()) <= 4 and live.id not in sources.proximity
    assert store.people_reads == (1 if signal else 0)
    # (e) nenhum campo guarda id de pessoa ou contagem de pessoas em comum
    dumped = json.dumps({f.name: getattr(sources, f.name) for f in dataclasses.fields(sources)}, default=str)
    assert not any(pid in dumped for pid in ids)
    assert {f.name for f in dataclasses.fields(sources)} == {"started", "records", "proximity", "df", "docs",
                                                                    "feedback", "langs"}


async def test_b39_people_rule_off_without_self_mark(tmp_path) -> None:
    store, live, m, _ids = await _people_env(tmp_path, self_mark=False)
    sources = await AdvisorRecall(store).load(exclude=live.id)
    assert sources.proximity[m["two_people"].id] == 0 and sources.proximity[m["all"].id] == 3
    assert store.people_reads == 0
    await store.set_setting("self_person_id", "")
    sources = await AdvisorRecall(store).load(exclude=live.id)
    assert sources.proximity[m["two_people"].id] == 0 and store.people_reads == 0


async def test_b39_one_on_one_rule(tmp_path) -> None:
    store = SpyStore(tmp_path / "db.sqlite")
    store.queries = []
    await store.initialize()
    me, ana, bia = [(await store.create_person(name)).id for name in ("Eu Mesmo", "Ana Lima", "Bia Reis")]
    await store.set_setting("self_person_id", me)
    live = await _meeting(store, "Planejamento semanal", people=[me, ana], days=0)
    one = await _meeting(store, "Revisão de contrato", people=[ana, bia])
    sources = await AdvisorRecall(store).load(exclude=live.id)
    assert sources.proximity[one.id] == 1  # uma pessoa em comum numa conversa a dois: +1, nunca mais


async def test_a9_df_over_written_records(tmp_path) -> None:
    store, live, m, _ids = await _people_env(tmp_path)
    sources = await AdvisorRecall(store).load(exclude=live.id)
    assert sources.docs == len(m) and sources.df["tarefa"] == len(m)
    assert (sources.df, sources.docs) == rules.doc_freq(sources.records)


async def test_a43_left_out_conversation(tmp_path) -> None:
    store, a, b, _trash, _archived = await _env(tmp_path)
    no = [dataclasses.replace(_vote(a.id, f"n{i}"), relevant=False) for i in range(2)]
    learned = rules.learned(no)
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=b.id, learned=learned)
    assert a.id not in sources.started and all(r.session_id != a.id for r in sources.records)
    found = await recall.records_for("o que ficou decidido sobre o prazo da proposta?", sources, names=[])
    assert all(r.session_id != a.id for r in found)
    kept = rules.learned([*no, dataclasses.replace(_vote(a.id, "y1"), relevant=True)])
    assert a.id in (await recall.load(exclude=b.id, learned=kept)).started


def _vote(cited: str, cid: str) -> AdvisorComment:
    return AdvisorComment(id=cid, session_id="old", at_ms=0, kind="recall", text="t", dedupe_key=f"recall:{cid}",
                                origin="rule", created_at=datetime.now(tz=UTC), source_kind="minutes",
                                source_session_id=cited, quote=f"linha {cid}")


# ------------------------------------------------------------------------- C2 (A-7, A-8 com o store)

LINE_Y = "Ferramenta de relatórios: o erro de exportação volta a ser tratado na sprint 12."


async def _minutes(store, title: str, line: str, *, days: int = 2) -> Session:
    started = datetime.now(tz=UTC) - timedelta(days=days)
    session = Session(id=new_id(), title=title, started_at=started, ended_at=started, status="stopped")
    await store.create_session(session)
    await store.save_summary(Summary(id=new_id(), session_id=session.id, highlights=[], decisions=[], action_items=[],
                                     raw_text="", created_at=started, notes_markdown=f"## Decisões\n- {line}\n"))
    return session


async def _worked(tmp_path):
    store = SpyStore(tmp_path / "db.sqlite")
    store.queries = []
    await store.initialize()
    live = await _minutes(store, "Daily de relatórios", "Ata de hoje", days=0)
    y = await _minutes(store, "Daily de relatórios", LINE_Y)
    x = await _minutes(store, "Infra", "Bug na ferramenta de deploy corrigido na atualização de terça.")
    z = await _minutes(store, "Banco", "Ata curta do banco")
    await store.add_segment(TranscriptSegment(
        id=new_id(), session_id=z.id, start_ms=0, end_ms=4000, source="loopback", speaker_cluster="v1",
        text="A ferramenta de relatórios ficou lenta depois da atualização do banco."))
    for i in range(3):
        await _minutes(store, f"Suporte {i}", "Ferramenta nova depois da atualização voltou ao normal.", days=3 + i)
    return store, live, y, x, z


async def test_a8_worked_example_with_store(tmp_path) -> None:
    store, live, y, *_ = await _worked(tmp_path)
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=live.id)
    line = "O bug na ferramenta de relatórios voltou depois da atualização?"
    found = await recall.records_for(line, sources, names=[])
    assert {r.session_id: r.proximity for r in found}[y.id] == 1
    picked = [(r.session_id, r.text) for r in rules.rank_meetings(line, found, df=sources.df, docs=sources.docs)]
    assert (y.id, LINE_Y) in picked
    assert not any("deploy" in text or "voltou ao normal" in text for _sid, text in picked)  # só palavra comum


async def test_a7_one_word_line_is_not_looked_up(tmp_path) -> None:
    store, live, *_ = await _worked(tmp_path)
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=live.id)
    found = await recall.records_for("Alguém mais viu bug na ferramenta?", sources, names=[])
    assert store.queries == [] and not rules.rank_meetings("Alguém mais viu bug na ferramenta?", found,
                                                         df=sources.df, docs=sources.docs)


async def test_records_carry_feedback(tmp_path) -> None:
    store, live, y, x, z = await _worked(tmp_path)
    votes = [dataclasses.replace(_vote(y.id, "s1"), relevant=True), dataclasses.replace(_vote(z.id, "n1"),
                                                                                         relevant=False)]
    recall = AdvisorRecall(store)
    sources = await recall.load(exclude=live.id, learned=rules.learned(votes))
    found = await recall.records_for("O bug na ferramenta de relatórios voltou depois da atualização?", sources,
                                     names=[])
    by = {(r.session_id, r.kind == "segment"): r.feedback for r in found}
    assert by[(y.id, False)] == 1 and by[(z.id, True)] == -2 and by[(x.id, False)] == 0
