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
