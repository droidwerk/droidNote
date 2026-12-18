"""Conselheiro S2, rotas (spec docs/specs/advisor.md: C25 caminho de erro, C27, C28, C44 rota, C46, C47)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import typing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from httpx import AsyncClient

from app.application.advisor import AdvisorService
from app.domain.models import AdvisorComment, Session, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id
from tests.conftest import auth
from tests.test_advisor_outside import FakeLlm

TASK_TEXT = "Enviar o contrato assinado ao jurídico"
DEFAULT_KINDS = ["answer", "remind", "correct", "alert", "task", "time"]  # talk_time off


class FakeBrief:
    def __init__(self, pending=()) -> None:
        self.pending = list(pending)

    async def for_session(self, session_id: str):
        return SimpleNamespace(pending=self.pending)


async def _session(store, title: str = "Reunião", status: str = "stopped") -> Session:
    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title=title, started_at=now, ended_at=now, status=status)
    await store.create_session(session)
    return session


def _events(queue: asyncio.Queue) -> list[dict]:
    out = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor":
            out.append(event)
    return out


@pytest.fixture
async def live(app):
    """Gravação falsa de reunião com uma tarefa aberta da série e o serviço do Conselheiro ligado."""
    container = app.state.container
    session = await _session(container.store, status="recording")
    await container.store.add_segment(TranscriptSegment(
        id=new_id(), session_id=session.id, start_ms=0, end_ms=60_000, text="Bom dia, vamos começar a reunião",
        speaker_cluster="v1", source="loopback"))
    task = await container.store.save_task(TaskItem(id=new_id(), text=TASK_TEXT, created_at=datetime.now(tz=UTC)))
    # 2.6.1 (backend.md B6, K4): o portão do V1 pede OpenAI, chave e aviso aceito; nenhum motor real.
    await container.store.set_setting("asr_api_key", "sk-test-invented")
    await container.store.set_setting("openai_disclaimer_accepted", "1")
    container.advisor = AdvisorService(container.store, container.bus, container.capture, FakeBrief([task]),
                                       ui_language=lambda: "pt", llm=FakeLlm(provider="openai"))
    state = container.capture.state
    state.recording, state.session_id = True, session.id
    queue = await container.bus.subscribe()
    try:
        yield SimpleNamespace(container=container, session=session, task=task, queue=queue)
    finally:
        await container.bus.unsubscribe(queue)
        state.recording, state.session_id = False, None


# ------------------------------------------------------------------------- C27


async def test_c27_check_route(client: AsyncClient, live) -> None:
    store = live.container.store
    await store.set_setting("advisor_mode", "off")
    assert (await client.post("/capture/advisor/check", headers=auth())).status_code == 409

    await store.set_setting("advisor_mode", "ask")
    response = await client.post("/capture/advisor/check", headers=auth())
    assert response.status_code == 200
    comments = response.json()["comments"]
    assert [c["kind"] for c in comments] == ["task"] and comments[0]["origin"] == "asked"
    assert TASK_TEXT in comments[0]["text"] and "dedupe_key" not in comments[0]
    events = _events(live.queue)
    assert len(events) == 1 and events[0]["silent"] is True
    second = await client.post("/capture/advisor/check", headers=auth())
    assert second.status_code == 200 and second.json() == {"comments": []}


async def test_c27_check_not_recording(client: AsyncClient, app) -> None:
    container = app.state.container
    await container.store.set_setting("advisor_mode", "ask")
    await container.store.set_setting("asr_api_key", "sk-test-invented")
    await container.store.set_setting("openai_disclaimer_accepted", "1")
    container.advisor = AdvisorService(container.store, container.bus, container.capture, FakeBrief(),
                                       ui_language=lambda: "pt", llm=FakeLlm(provider="openai"))
    response = await client.post("/capture/advisor/check", headers=auth())
    assert response.status_code == 409
    assert response.json() == {"detail": "advisor_unavailable", "reason": "not_recording"}  # B-14


# --------------------------------------------------------------- C25 (erro)


async def test_c25_check_error_is_fixed_text(client: AsyncClient, live, caplog, monkeypatch) -> None:
    caplog.set_level(logging.DEBUG)
    await live.container.store.set_setting("advisor_mode", "ask")

    async def boom():
        raise RuntimeError("schema do pedido")

    monkeypatch.setattr(live.container.advisor, "check_now", boom)
    response = await client.post("/capture/advisor/check", headers=auth())
    assert response.status_code == 500
    assert "schema do pedido" not in response.text
    assert response.json()["detail"] == "Não consegui verificar agora."
    for record in caplog.records:
        assert "schema do pedido" not in record.getMessage()
        assert "schema do pedido" not in (record.exc_text or "")


# ------------------------------------------------------------ C28 (ajustes)


async def test_c28_settings_round_trip_and_defaults(client: AsyncClient) -> None:
    out = (await client.get("/setup/settings", headers=auth())).json()
    assert out["advisor_kinds"] == DEFAULT_KINDS  # B-23
    assert out["advisor_balloon_s"] == 15

    body = {"advisor_kinds": ["remind", "talk_time"], "advisor_balloon_s": 0}
    assert (await client.put("/setup/settings", headers=auth(), json=body)).status_code == 200
    out = (await client.get("/setup/settings", headers=auth())).json()
    assert out["advisor_kinds"] == ["remind", "talk_time"]
    assert out["advisor_balloon_s"] == 0

    for bad in ({"advisor_balloon_s": 5}, {"advisor_kinds": ["mood"]}, {"advisor_kinds": ["task"] * 13}):
        assert (await client.put("/setup/settings", headers=auth(), json=bad)).status_code == 422


async def test_c28_stored_off_list_and_bad_values(client: AsyncClient, app) -> None:
    store = app.state.container.store
    await store.set_setting("advisor_kinds_off", '["talk_time", "task"]')
    await store.set_setting("advisor_max", "7")  # B-20: guardado à mão, nunca lido
    await store.set_setting("advisor_balloon_s", "x")
    response = await client.get("/setup/settings", headers=auth())
    assert response.status_code == 200
    out = response.json()
    # espécie nova chega ligada
    assert out["advisor_kinds"] == ["answer", "remind", "correct", "alert", "time"]
    assert "advisor_max" not in out and out["advisor_balloon_s"] == 15
    await store.set_setting("advisor_kinds_off", "{")
    assert (await client.get("/setup/settings", headers=auth())).json()["advisor_kinds"] == DEFAULT_KINDS


# ------------------------------------------------------------ C68 (ajustes da S5)


async def _put(client: AsyncClient, body: dict) -> dict:
    assert (await client.put("/setup/settings", headers=auth(), json=body)).status_code == 200
    return (await client.get("/setup/settings", headers=auth())).json()


async def test_c68_advisor_web_settings(client: AsyncClient, app) -> None:
    store = app.state.container.store
    out = (await client.get("/setup/settings", headers=auth())).json()
    assert out["advisor_web"] is False  # ausente lê como desligado
    assert out["advisor_web_day_max"] == 20 and out["advisor_web_session_max"] == 5
    assert "advisor_web_max" not in out

    assert (await _put(client, {"provider": "openai", "advisor_web": True}))["advisor_web"] is True
    assert (await _put(client, {"advisor_web": False}))["advisor_web"] is False
    assert (await _put(client, {"advisor_web": True}))["advisor_web"] is True
    # Trocar para o motor local desliga e não volta sozinho.
    assert (await _put(client, {"provider": "neste_pc"}))["advisor_web"] is False
    assert await store.get_setting("advisor_web") == "0"
    assert (await _put(client, {"provider": "openai"}))["advisor_web"] is False
    # Motor local com advisor_web true: aceito, guarda desligado.
    assert (await _put(client, {"provider": "neste_pc", "advisor_web": True}))["advisor_web"] is False

    before = await store.get_setting("advisor_web_max")
    out = await _put(client, {"advisor_web_max": 10})
    assert "advisor_web_max" not in out and await store.get_setting("advisor_web_max") == before


async def test_c68_style_settings_round_trip(client: AsyncClient) -> None:
    out = (await client.get("/setup/settings", headers=auth())).json()
    assert out["advisor_instructions"] == "" and out["advisor_tone"] == "neutral" and out["advisor_length"] == "short"
    body = {"advisor_instructions": "  Respostas bem curtas.  ", "advisor_tone": "warm", "advisor_length": "normal"}
    out = await _put(client, body)
    assert out["advisor_instructions"] == "Respostas bem curtas."
    assert out["advisor_tone"] == "warm" and out["advisor_length"] == "normal"
    for bad in ({"advisor_tone": "rude"}, {"advisor_length": "long"}, {"advisor_instructions": "x" * 501}):
        assert (await client.put("/setup/settings", headers=auth(), json=bad)).status_code == 422


# ------------------------------------------------------------------------- C46


async def test_c46_routes_need_token(client: AsyncClient, app) -> None:
    store = app.state.container.store
    session = await _session(store)
    comment = AdvisorComment(id=new_id(), session_id=session.id, at_ms=0, kind="time", text="x",
                             dedupe_key="time:10", origin="rule", created_at=datetime.now(tz=UTC))
    await store.add_advisor_comment(comment)
    assert (await client.post("/capture/advisor/check")).status_code == 401
    assert (await client.delete(f"/sessions/{session.id}/advisor/{comment.id}")).status_code == 401
    # 2.6.1 (B-10): voto e reset também pedem o token.
    vote = f"/sessions/{session.id}/advisor/{comment.id}/relevant"
    assert (await client.put(vote, json={"relevant": False})).status_code == 401
    assert (await client.delete("/setup/advisor/feedback")).status_code == 401
    assert (await store.list_advisor_comments(session.id))[0].relevant is None
    assert len(await store.list_advisor_comments(session.id)) == 1


# ------------------------------------------------ C28 (sessão), C44 (rota), C47


def _comment(session_id: str, key: str, at_ms: int, *, kind: str = "time", text: str = "Faltam 5 min.") -> AdvisorComment:
    return AdvisorComment(id=new_id(), session_id=session_id, at_ms=at_ms, kind=kind, text=text,
                          dedupe_key=key, origin="rule", created_at=datetime.now(tz=UTC))


async def test_c28_c47_detail_and_delete(client: AsyncClient, app) -> None:
    container = app.state.container
    session = await _session(container.store)
    late, early = _comment(session.id, "question:a", 90_000, kind="question"), _comment(session.id, "time:10", 30_000)
    await container.store.add_advisor_comment(late)
    await container.store.add_advisor_comment(early)
    detail = (await client.get(f"/sessions/{session.id}", headers=auth())).json()
    assert [c["id"] for c in detail["advisor_comments"]] == [early.id, late.id]
    assert set(detail["advisor_comments"][0]) == {"id", "session_id", "at_ms", "seek_ms", "kind", "text", "origin",
                                                  "created_at", "worded", "source", "relevant"}
    assert detail["advisor_comments"][0]["relevant"] is None

    queue = await container.bus.subscribe()
    try:
        url = f"/sessions/{session.id}/advisor/{early.id}"
        assert (await client.delete(url, headers=auth())).status_code == 204
        assert _events(queue) == [{"type": "advisor", "session_id": session.id, "removed": [early.id]}]
        assert (await client.delete(url, headers=auth())).status_code == 404
        assert (await client.delete(f"/sessions/nope/advisor/{late.id}", headers=auth())).status_code == 404
        assert _events(queue) == []
    finally:
        await container.bus.unsubscribe(queue)
    detail = (await client.get(f"/sessions/{session.id}", headers=auth())).json()
    assert [c["id"] for c in detail["advisor_comments"]] == [late.id]


async def test_c44_segment_edit_through_route(client: AsyncClient, app) -> None:
    store = app.state.container.store
    session = await _session(store)
    quote = "E quem valida o schema do pedido antes disso?"
    segment = TranscriptSegment(id=new_id(), session_id=session.id, start_ms=0, end_ms=4000, text=quote,
                                speaker_cluster="v1", source="loopback")
    await store.add_segment(segment)
    await store.add_advisor_comment(_comment(session.id, f"question:{segment.id}", 50_000, kind="question",
                                             text=f"Uma pergunta ficou sem resposta: “{quote}”"))
    response = await client.patch(f"/sessions/{session.id}/segments/{segment.id}", headers=auth(),
                                  json={"text": "E quem valida o pedido?"})
    assert response.status_code == 200
    detail = (await client.get(f"/sessions/{session.id}", headers=auth())).json()
    assert detail["advisor_comments"] == []
    markdown = (await client.get(f"/sessions/{session.id}/export", headers=auth(), params={"format": "markdown"})).text
    assert "schema do pedido" not in markdown


# ------------------------------------------------------------------ C57 (S4): verificação com recall


async def test_check_route_returns_document_sourced_card(client: AsyncClient, app) -> None:
    """POST /capture/advisor/check devolve o que o serviço devolveu; fonte de documento sai com o nome dele e sem
    data nem trecho copiado."""
    from app.domain.models import ChatDocument, DocumentChunk

    container = app.state.container
    store = container.store
    b = await _session(store, status="recording")
    doc = ChatDocument(id=new_id(), name="Orçamento 2027.xlsx", kind="xlsx", size=1, pages=1, chunks=1, chars=1,
                       created_at=datetime.now(tz=UTC), session_id=b.id)
    await store.save_document(doc, [DocumentChunk(doc.id, 0, "Verba de viagem: 40 mil.")])
    card = AdvisorComment(id=new_id(), session_id=b.id, at_ms=1_000, kind="answer", text="A verba é de 40 mil.",
                          dedupe_key="asked:1", origin="asked", created_at=datetime.now(tz=UTC), worded=True,
                          source_kind="document", source_session_id=b.id, source_id=doc.id,
                          quote="Verba de viagem: 40 mil.")
    assert await store.add_advisor_comment(card)

    async def check_now():
        return await store.list_advisor_comments(b.id)

    async def available():
        return "ok"

    await store.set_setting("advisor_mode", "ask")
    container.advisor = SimpleNamespace(check_now=check_now, available=available)
    state = container.capture.state
    state.recording, state.session_id = True, b.id
    try:
        response = await client.post("/capture/advisor/check", headers=auth())
    finally:
        state.recording, state.session_id = False, None
    [comment] = response.json()["comments"]
    assert comment["kind"] == "answer" and comment["origin"] == "asked"
    assert comment["source"] == {"kind": "document", "session_id": b.id, "title": "Orçamento 2027.xlsx",
                                 "started_at": None, "ms": None, "url": None}
    assert "quote" not in comment


# ============================================================ advisor 2.6.1 B3 (backend.md B-19 a B-25, B-37)


def _app_sources() -> dict[str, str]:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    return {str(path.relative_to(root)): path.read_text(encoding="utf-8") for path in root.rglob("*.py")}


async def test_b3_advisor_max_ignored(client: AsyncClient, app) -> None:
    """B-19: o campo saiu da leitura; quem ainda manda recebe 200 e nada é gravado."""
    store = app.state.container.store
    assert "advisor_max" not in (await client.get("/setup/settings", headers=auth())).json()
    for value in (10, 7):
        assert (await client.put("/setup/settings", headers=auth(), json={"advisor_max": value})).status_code == 200
    assert await store.get_setting("advisor_max") is None
    assert "advisor_max" not in (await client.get("/setup/settings", headers=auth())).json()


async def test_b3_available_codes(client: AsyncClient, app) -> None:
    """B-21: um caso por código, pela rota."""
    store = app.state.container.store
    await store.set_setting("asr_api_key", "sk-test-invented")
    await store.set_setting("openai_disclaimer_accepted", "1")
    assert (await _put(client, {"provider": "neste_pc"}))["advisor_available"] == "needs_openai"
    assert (await _put(client, {"provider": "openai"}))["advisor_available"] == "ok"
    await store.set_setting("openai_disclaimer_accepted", "0")
    assert (await client.get("/setup/settings", headers=auth())).json()["advisor_available"] == "needs_notice"
    await store.set_setting("asr_api_key", "")
    assert (await client.get("/setup/settings", headers=auth())).json()["advisor_available"] == "needs_key"


async def test_b3_mode_kept_on_engine_change(client: AsyncClient, app, monkeypatch) -> None:
    """B-22: trocar o motor não reescreve advisor_mode."""
    store = app.state.container.store
    await store.set_setting("advisor_mode", "auto")
    await store.set_setting("asr_api_key", "sk-test-invented")
    await store.set_setting("openai_disclaimer_accepted", "1")
    await _put(client, {"provider": "openai"})
    writes: list[str] = []
    real = store.set_setting

    async def spy(key: str, value: str) -> None:
        writes.append(key)
        await real(key, value)

    monkeypatch.setattr(store, "set_setting", spy)
    out = await _put(client, {"provider": "neste_pc"})
    assert (out["advisor_mode"], out["advisor_available"]) == ("auto", "needs_openai")
    out = await _put(client, {"provider": "openai"})
    assert (out["advisor_mode"], out["advisor_available"]) == ("auto", "ok")
    assert writes and "advisor_mode" not in writes


async def test_b3_kinds_twelve(client: AsyncClient) -> None:
    """As doze espécies guardáveis entram (antigas viram as de hoje); treze ou uma desconhecida dão 422."""
    from app.domain.models import ADVISOR_KINDS, ADVISOR_STORED_KINDS
    from app.schemas.api import AdvisorStoredKind

    assert typing.get_args(AdvisorStoredKind) == ADVISOR_STORED_KINDS
    twelve = list(ADVISOR_STORED_KINDS)
    assert (await _put(client, {"advisor_kinds": twelve}))["advisor_kinds"] == list(ADVISOR_KINDS)
    for bad in ({"advisor_kinds": twelve + ["task"]}, {"advisor_kinds": ["mood"]}):
        assert (await client.put("/setup/settings", headers=auth(), json=bad)).status_code == 422


@pytest.mark.parametrize(("off", "expected_off"), [
    (None, ["talk_time"]),
    ('["suggestion"]', ["answer", "alert"]),
    ('["recall"]', ["remind"]),
    ('["fact"]', ["correct"]),
    ('["outside"]', []),
    ('["question"]', []),
    ('["talk_time", "question", "outside", "recall", "fact"]', ["remind", "correct", "talk_time"]),
    ('["suggestion", "alert", "task"]', ["answer", "alert", "task"]),
])
async def test_c11_old_kinds_off_read_as_new(client: AsyncClient, app, off, expected_off) -> None:
    """Desligadas guardadas por versão antiga: lidas pela tabela de troca, sem regravar; a segunda leitura é igual."""
    from app.domain.models import ADVISOR_KINDS

    store = app.state.container.store
    if off is not None:
        await store.set_setting("advisor_kinds_off", off)
    first = (await client.get("/setup/settings", headers=auth())).json()["advisor_kinds"]
    assert first == [kind for kind in ADVISOR_KINDS if kind not in expected_off]
    assert (await client.get("/setup/settings", headers=auth())).json()["advisor_kinds"] == first
    assert await store.get_setting("advisor_kinds_off") == off


async def test_c11_put_old_ids_saves_only_new(client: AsyncClient, app) -> None:
    """Janela antiga manda a lista ligada com ids antigos: grava só ids de hoje, e reenviar dá o mesmo."""
    store = app.state.container.store
    old_on = ["task", "time", "question", "recall", "fact", "outside"]  # "suggestion" desligada
    out = await _put(client, {"advisor_kinds": old_on})
    assert out["advisor_kinds"] == ["remind", "correct", "task", "time"]
    saved = json.loads(await store.get_setting("advisor_kinds_off"))
    assert saved == ["answer", "alert", "talk_time"]
    assert (await _put(client, {"advisor_kinds": out["advisor_kinds"]}))["advisor_kinds"] == out["advisor_kinds"]
    assert json.loads(await store.get_setting("advisor_kinds_off")) == saved


def test_b3_no_advisor_max_in_code() -> None:
    """B-24 e B-25 (A-5): grep no código do app."""
    sources = _app_sources()
    assert [name for name, text in sources.items() if re.search(r"advisor_max|ADVISOR_MAX_VALUES|max_total", text)] == []
    hits = [(name, line.strip()) for name, text in sources.items()
            for line in text.splitlines() if re.search(r"\bavailability\(", line)]
    assert len(hits) == 2, hits
    assert sum(line.startswith("def availability(") for _, line in hits) == 1


async def test_b3_upgrade_of_advisor_user(client: AsyncClient, app) -> None:
    """Quem usava o Conselheiro no 2.6.0 recebe as espécies novas ligadas, sem confirmação."""
    import sqlite3

    from tests.test_advisor_store import SCHEMA_260

    store = app.state.container.store
    await _put(client, {"provider": "openai"})
    for key, value in (("advisor_mode", "auto"), ("asr_api_key", "sk-test-invented"),
                       ("openai_disclaimer_accepted", "1"), ("advisor_kinds_off", '["talk_time"]')):
        await store.set_setting(key, value)

    def settings_rows() -> list[tuple]:
        with sqlite3.connect(store._path) as db:
            return sorted(db.execute("SELECT * FROM settings").fetchall())

    with sqlite3.connect(store._path) as db:
        db.executescript("DROP TABLE advisor_comments;" + SCHEMA_260)
    before = settings_rows()
    await store.initialize()
    out = (await client.get("/setup/settings", headers=auth())).json()
    assert (out["advisor_mode"], out["advisor_available"]) == ("auto", "ok")
    assert "answer" in out["advisor_kinds"]
    assert settings_rows() == before

    kinds = [kind for kind in out["advisor_kinds"] if kind != "answer"]
    assert "answer" not in (await _put(client, {"advisor_kinds": kinds}))["advisor_kinds"]
    await store.initialize()
    assert "answer" not in (await client.get("/setup/settings", headers=auth())).json()["advisor_kinds"]
    assert not [name for name, text in _app_sources().items() if re.search(r"advisor_confirm|advisor_accept", text)]


# ============================================================ advisor 2.6.1 B2 rotas (backend.md B-8 a B-11)


def _comment_events(queue: asyncio.Queue) -> list[dict]:
    return [event for event in _events(queue) if "comment" in event]


async def _two_comments(store):
    a, b = await _session(store, "A"), await _session(store, "B")
    ca, cb = _comment(a.id, "time:10", 30_000), _comment(b.id, "time:10", 30_000)
    await store.add_advisor_comment(ca)
    await store.add_advisor_comment(cb)
    return a, b, ca, cb


async def _relevant(store, session_id: str) -> dict[str, bool | None]:
    return {c.id: c.relevant for c in await store.list_advisor_history(session_id)}


async def test_b2_vote_route(client: AsyncClient, app) -> None:
    container = app.state.container
    a, _b, ca, _cb = await _two_comments(container.store)
    url = f"/sessions/{a.id}/advisor/{ca.id}/relevant"
    queue = await container.bus.subscribe()
    try:
        for value in (False, True, None):
            response = await client.put(url, headers=auth(), json={"relevant": value})
            assert response.status_code == 200 and response.json()["relevant"] is value
            assert response.json()["id"] == ca.id
            detail = (await client.get(f"/sessions/{a.id}", headers=auth())).json()
            assert detail["advisor_comments"][0]["relevant"] is value
            [event] = _comment_events(queue)
            assert event["silent"] is True and event["comment"]["id"] == ca.id
            assert event["comment"]["relevant"] is value
    finally:
        await container.bus.unsubscribe(queue)


async def test_b2_vote_not_found(client: AsyncClient, app) -> None:
    store = app.state.container.store
    a, b, ca, cb = await _two_comments(store)
    trashed = await _session(store, "Lixeira")
    ct = _comment(trashed.id, "time:10", 30_000)
    await store.add_advisor_comment(ct)
    await store.set_session_deleted(trashed.id, datetime.now(tz=UTC))
    src = await _session(store, "Fonte")
    seg = TranscriptSegment(id=new_id(), session_id=src.id, start_ms=0, end_ms=4000, text="A entrega ficou para o dia 15",
                            speaker_cluster="v1", source="loopback")
    await store.add_segment(seg)
    hidden = AdvisorComment(id=new_id(), session_id=a.id, at_ms=60_000, kind="recall", text="Dito antes.",
                            dedupe_key=f"recall:{seg.id}", origin="rule", created_at=datetime.now(tz=UTC),
                            source_kind="segment", source_session_id=src.id, source_id=seg.id, quote=seg.text)
    assert await store.add_advisor_comment(hidden, source_text=seg.text)
    await store.set_session_deleted(src.id, datetime.now(tz=UTC))

    for session_id, comment_id in (("nope", ca.id), (trashed.id, ct.id), (a.id, "nope"), (a.id, cb.id),
                                   (a.id, hidden.id)):
        url = f"/sessions/{session_id}/advisor/{comment_id}/relevant"
        assert (await client.put(url, headers=auth(), json={"relevant": True})).status_code == 404, comment_id
    assert set((await _relevant(store, a.id)).values()) == {None}
    assert set((await _relevant(store, b.id)).values()) == {None}
    assert (await _relevant(store, trashed.id))[ct.id] is None


async def test_b2_vote_bad_body(client: AsyncClient, app) -> None:
    store = app.state.container.store
    a, _b, ca, _cb = await _two_comments(store)
    url = f"/sessions/{a.id}/advisor/{ca.id}/relevant"
    for body in ({}, {"relevant": "yes"}, {"relevant": 2}, {"relevant": "true"}, {"relevant": 1}):
        assert (await client.put(url, headers=auth(), json=body)).status_code == 422, body
    assert (await _relevant(store, a.id))[ca.id] is None
    assert (await client.get("/capture/advisor/status", headers=auth())).status_code in (404, 405)


async def test_b2_reset_route(client: AsyncClient, app) -> None:
    container = app.state.container
    store = container.store
    a, b, ca, cb = await _two_comments(store)
    extra = _comment(a.id, "question:x", 60_000, kind="question")
    await store.add_advisor_comment(extra)
    for session_id, comment_id, value in ((a.id, ca.id, True), (a.id, extra.id, False), (b.id, cb.id, True)):
        assert await store.set_advisor_relevance(session_id, comment_id, value)
    await store.set_setting("advisor_usage", '{"day": "2026-12-08", "n": 4}')
    await store.set_setting("advisor_web_usage", '{"day": "2026-12-08", "day_n": 2}')
    container.advisor = AdvisorService(store, container.bus, container.capture, FakeBrief(), ui_language=lambda: "pt")
    flags: list[bool] = []
    real = container.advisor.feedback_changed
    container.advisor.feedback_changed = lambda: (flags.append(True), real())[1]
    queue = await container.bus.subscribe()
    try:
        first = await client.delete("/setup/advisor/feedback", headers=auth())
        assert first.status_code == 200 and first.json() == {"cleared": 3}
        assert await store.list_advisor_feedback() == []
        assert len(await store.list_advisor_history(a.id)) == 2 and len(await store.list_advisor_history(b.id)) == 1
        assert (await client.delete("/setup/advisor/feedback", headers=auth())).json() == {"cleared": 0}
        assert [e for e in _events(queue) if "feedback_reset" in e] == [{"type": "advisor", "feedback_reset": True}] * 2
    finally:
        await container.bus.unsubscribe(queue)
    assert flags == [True, True]
    assert await store.get_setting("advisor_usage") == '{"day": "2026-12-08", "n": 4}'
    assert await store.get_setting("advisor_web_usage") == '{"day": "2026-12-08", "day_n": 2}'
    assert (await client.post("/advisor/feedback/forget", headers=auth())).status_code == 404


async def test_b2_check_unavailable_reason(client: AsyncClient, live) -> None:
    """B-14 (A-3): 409 com `reason`, nesta ordem: disponibilidade, gravação, modo."""
    store = live.container.store
    await store.set_setting("advisor_mode", "ask")
    live.container.advisor = AdvisorService(store, live.container.bus, live.container.capture, FakeBrief(),
                                            ui_language=lambda: "pt")  # motor neste_pc
    response = await client.post("/capture/advisor/check", headers=auth())
    assert response.status_code == 409
    assert response.json() == {"detail": "advisor_unavailable", "reason": "needs_openai"}

    live.container.advisor = AdvisorService(store, live.container.bus, live.container.capture, FakeBrief(),
                                            ui_language=lambda: "pt", llm=FakeLlm(provider="openai"))
    await store.set_setting("advisor_mode", "off")
    response = await client.post("/capture/advisor/check", headers=auth())
    assert response.status_code == 409
    assert response.json() == {"detail": "advisor_unavailable", "reason": "off"}
