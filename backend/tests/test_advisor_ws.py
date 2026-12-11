from __future__ import annotations

import asyncio

from httpx import AsyncClient

from app.api.v1.endpoints.ws import hello_payload
from tests.conftest import auth

STATUS_KEYS = {"available", "web", "last", "counts", "caps"}
SIX = {"check", "suggest", "addressed", "outside", "web_session", "web_day", "day"}
HELLO_KEYS = {"type", "recording", "session_id", "started_at", "paused", "paused_ms", "paused_at", "idle_alert"}


def _no_status(advisor: dict) -> dict:
    assert set(advisor["status"]) == STATUS_KEYS
    return {key: value for key, value in advisor.items() if key != "status"}


def _advisor_events(queue: asyncio.Queue) -> list[dict]:
    events = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor" and "status" not in event:
            events.append(event)
    return events


async def test_c5_hello_mode_and_mode_event(client: AsyncClient, app) -> None:
    container = app.state.container
    hello = await hello_payload(container)
    assert hello["advisor"]["mode"] == "off"
    assert set(hello) - {"advisor"} == HELLO_KEYS
    assert hello["type"] == "hello" and hello["recording"] is False

    queue = await container.bus.subscribe()
    try:
        response = await client.put("/setup/settings", headers=auth(), json={"advisor_mode": "ask"})
        assert response.status_code == 200
        assert _advisor_events(queue) == [{"type": "advisor", "mode": "ask"}]
        assert (await hello_payload(container))["advisor"]["mode"] == "ask"

        # Mesmo modo de novo, ou PUT sem o campo: nenhum evento do Conselheiro.
        await client.put("/setup/settings", headers=auth(), json={"advisor_mode": "ask"})
        await client.put("/setup/settings", headers=auth(), json={"auto_gain": False})
        assert _advisor_events(queue) == []
    finally:
        await container.bus.unsubscribe(queue)


# ------------------------------------------------------------- S2: C29


async def test_c29_hello_comments(app) -> None:
    from datetime import UTC, datetime

    from app.domain.models import AdvisorComment, Session
    from app.infrastructure.persistence.sqlite import new_id

    container = app.state.container
    store = container.store
    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title="Reunião", started_at=now, ended_at=None, status="recording")
    await store.create_session(session)

    def row(kind, key, at_ms, origin="rule"):
        return AdvisorComment(id=new_id(), session_id=session.id, at_ms=at_ms, kind=kind, text="x",
                              dedupe_key=key, origin=origin, created_at=now)

    await store.add_advisor_comment(row("time", "time:10", 1000))
    await store.add_advisor_comment(row("question", "question:a", 2000))
    state = container.capture.state
    try:
        hello = await hello_payload(container)
        assert _no_status(hello["advisor"]) == {"mode": "off", "session_id": None, "comments": []}

        state.recording, state.session_id = True, session.id
        await store.set_setting("advisor_mode", "auto")
        advisor = (await hello_payload(container))["advisor"]
        assert advisor["session_id"] == session.id and [c["at_ms"] for c in advisor["comments"]] == [1000, 2000]
        assert "dedupe_key" not in advisor["comments"][0]

        await store.set_setting("advisor_mode", "off")
        assert _no_status((await hello_payload(container))["advisor"]) == {
            "mode": "off", "session_id": None, "comments": []}

        await store.set_setting("advisor_mode", "auto")
        await store.add_advisor_comment(row("task", "task:x", 3000))
        for i in range(25):
            await store.add_advisor_comment(row("task", f"asked:{i}", 10_000 + i, "asked"))
        comments = (await hello_payload(container))["advisor"]["comments"]
        assert len(comments) == 20
        assert [c["at_ms"] for c in comments] == [10_000 + i for i in range(5, 25)]
    finally:
        state.recording, state.session_id = False, None


# ============================================================ advisor 2.6.1 B2.7 (backend.md B-13, B-15 a B-17)


def _service(container, llm=None):
    from app.application.advisor import AdvisorService
    from tests.test_advisor_api import FakeBrief

    return AdvisorService(container.store, container.bus, container.capture, FakeBrief(), ui_language=lambda: "pt",
                          llm=llm)


async def _recording_session(store):
    from datetime import UTC, datetime

    from app.domain.models import Session
    from app.infrastructure.persistence.sqlite import new_id

    now = datetime.now(tz=UTC)
    session = Session(id=new_id(), title="ZZ-TITULO-REUNIAO", started_at=now, ended_at=None, status="recording")
    await store.create_session(session)
    return session


async def test_b2_hello_status_and_full_text(app) -> None:
    """B-13 e B-15 (A-54)."""
    from datetime import UTC, datetime

    from app.domain.models import AdvisorComment
    from app.infrastructure.persistence.sqlite import new_id

    container = app.state.container
    container.advisor = _service(container)  # motor neste_pc
    hello = await hello_payload(container)
    status = hello["advisor"]["status"]
    assert set(status) == STATUS_KEYS and "available" not in hello["advisor"]
    assert status["available"] == "needs_openai" and status["last"] is None
    assert set(status["counts"]) == SIX and set(status["caps"]) == SIX
    assert status["caps"] == {"check": 20, "suggest": 60, "addressed": 30, "outside": 5, "web_session": 5,
                              "web_day": 20, "day": 150}
    assert set(hello) - {"advisor"} == HELLO_KEYS

    store = container.store
    session = await _recording_session(store)
    text = "Dito na reunião anterior: " + "a" * 474
    assert len(text) == 500
    await store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=session.id, at_ms=1000, kind="recall", text=text, dedupe_key="recall:x",
        origin="rule", created_at=datetime.now(tz=UTC)))
    state = container.capture.state
    try:
        state.recording, state.session_id = True, session.id
        await store.set_setting("advisor_mode", "auto")
        hello = await hello_payload(container)
        [comment] = hello["advisor"]["comments"]
        assert comment["text"] == text and "relevant" in comment and comment["relevant"] is None
        assert set(hello["advisor"]["status"]) == STATUS_KEYS
        assert set(hello) - {"advisor"} == HELLO_KEYS
        await store.set_setting("advisor_mode", "off")
        assert set((await hello_payload(container))["advisor"]["status"]) == STATUS_KEYS
    finally:
        state.recording, state.session_id = False, None


async def test_b2_status_closed_default(app, monkeypatch) -> None:
    """B-13: serviço que devolve {} ainda manda `needs_openai`; sem serviço também."""
    container = app.state.container
    assert (await hello_payload(container))["advisor"]["status"]["available"] == "needs_openai"
    container.advisor = _service(container)

    async def empty():
        return {}

    monkeypatch.setattr(container.advisor, "status", empty)
    status = (await hello_payload(container))["advisor"]["status"]
    assert set(status) == STATUS_KEYS and status["available"] == "needs_openai"


async def test_b2_status_has_no_text_and_no_people(app) -> None:
    """B-16, metade da forma (a rodada completa é do V6): chaves exatas, nada de texto, título, URL ou pessoa."""
    import json
    from datetime import UTC, datetime

    from app.domain.models import AdvisorComment
    from app.infrastructure.persistence.sqlite import new_id

    container = app.state.container
    store = container.store
    container.advisor = _service(container)
    session = await _recording_session(store)
    await store.set_session_participants(session.id, ["ZZ-PESSOA-1", "ZZ-PESSOA-2"])
    await store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=session.id, at_ms=1000, kind="outside", text="ZZ-TEXTO-COMENTARIO",
        dedupe_key="outside:x", origin="rule", created_at=datetime.now(tz=UTC), source_kind="web",
        source_url="https://zz-host.example/a"))
    state = container.capture.state
    try:
        state.recording, state.session_id = True, session.id
        await store.set_setting("advisor_mode", "auto")
        status = (await hello_payload(container))["advisor"]["status"]
    finally:
        state.recording, state.session_id = False, None
    assert set(status) == STATUS_KEYS
    dumped = json.dumps(status)
    for secret in ("ZZ-TEXTO", "zz-host", "ZZ-TITULO", "ZZ-PESSOA"):
        assert secret not in dumped


async def test_b2_status_event_on_settings_change(client: AsyncClient, app) -> None:
    """B-17: trocar o motor publica um evento de status; PUT que não muda nada não publica."""
    container = app.state.container
    store = container.store
    await store.set_setting("asr_api_key", "sk-test-invented")
    await store.set_setting("openai_disclaimer_accepted", "1")
    container.advisor = _service(container, llm=container.llm)
    assert (await client.put("/setup/settings", headers=auth(), json={"provider": "openai"})).status_code == 200
    queue = await container.bus.subscribe()
    try:
        await client.put("/setup/settings", headers=auth(), json={"provider": "neste_pc"})
        events = [e for e in _drain(queue) if "status" in e]
        assert len(events) == 1 and events[0]["status"]["available"] == "needs_openai"
        assert events[0]["session_id"] is None
        await client.put("/setup/settings", headers=auth(), json={"auto_gain": False})
        assert [e for e in _drain(queue) if "status" in e] == []
    finally:
        await container.bus.unsubscribe(queue)


def _drain(queue: asyncio.Queue) -> list[dict]:
    out = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor":
            out.append(event)
    return out
