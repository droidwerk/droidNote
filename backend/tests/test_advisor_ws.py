from __future__ import annotations

import asyncio

from httpx import AsyncClient

from app.api.v1.endpoints.ws import hello_payload
from tests.conftest import auth

HELLO_KEYS = {"type", "recording", "session_id", "started_at", "paused", "paused_ms", "paused_at", "idle_alert"}


def _advisor_events(queue: asyncio.Queue) -> list[dict]:
    events = []
    while not queue.empty():
        event = queue.get_nowait()
        if event.get("type") == "advisor":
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
        assert hello["advisor"] == {"mode": "off", "session_id": None, "comments": []}

        state.recording, state.session_id = True, session.id
        await store.set_setting("advisor_mode", "auto")
        advisor = (await hello_payload(container))["advisor"]
        assert advisor["session_id"] == session.id and [c["at_ms"] for c in advisor["comments"]] == [1000, 2000]
        assert "dedupe_key" not in advisor["comments"][0]

        await store.set_setting("advisor_mode", "off")
        assert (await hello_payload(container))["advisor"] == {"mode": "off", "session_id": None, "comments": []}

        await store.set_setting("advisor_mode", "auto")
        await store.add_advisor_comment(row("task", "task:x", 3000))
        for i in range(25):
            await store.add_advisor_comment(row("task", f"asked:{i}", 10_000 + i, "asked"))
        comments = (await hello_payload(container))["advisor"]["comments"]
        assert len(comments) == 20
        assert [c["at_ms"] for c in comments] == [10_000 + i for i in range(5, 25)]
    finally:
        state.recording, state.session_id = False, None
