from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from httpx import AsyncClient

from app.core.i18n import ui_message
from app.domain.models import Session
from app.infrastructure.persistence.sqlite import new_id
from tests.conftest import auth
from tests.fakes import FakeLlm


class _GateLlm(FakeLlm):
    """Stream que só termina quando o teste libera; conta as chamadas ao modelo."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.calls = 0
        self.fail = fail

    async def generate_text_stream(self, prompt: str, on_token, *, system: str | None = None, images=None) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("engine down")
        await self.gate.wait()
        on_token("Resposta.")
        return "Resposta."


async def _session(store, status: str) -> Session:
    session = Session(
        id=new_id(),
        title="Reunião",
        started_at=datetime.now(tz=UTC),
        ended_at=None,
        status=status,
        language="pt",
        capture_mode="meeting",
    )
    await store.create_session(session)
    return session


async def _ask(client: AsyncClient, session_id: str | None = None):
    body = {"message": "O que foi decidido?", "ui_language": "pt"}
    if session_id:
        body["session_id"] = session_id
    # Prazo: sem a trava, a segunda pergunta ficaria esperando o modelo para sempre.
    return await asyncio.wait_for(client.post("/chat/ask", headers=auth(), json=body), 10)


def _events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


async def _until(check) -> None:
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def test_c41_second_live_ask_is_refused_while_one_streams(client: AsyncClient, app) -> None:
    container = app.state.container
    llm = _GateLlm()
    container.chat._llm = llm
    live = await _session(container.store, "recording")
    done = await _session(container.store, "stopped")
    state = container.capture.state
    state.recording, state.session_id = True, live.id
    try:
        first = asyncio.create_task(_ask(client, live.id))
        await _until(lambda: llm.calls == 1)

        busy = await _ask(client, live.id)
        assert busy.status_code == 409
        assert busy.json()["detail"] == ui_message("pt", "chat_live_busy")
        assert llm.calls == 1

        # Conversa que não é a gravada nunca é recusada (e conta no contador).
        other = asyncio.create_task(_ask(client, done.id))
        await _until(lambda: llm.calls == 2)

        llm.gate.set()
        assert (await first).status_code == 200
        finished = await other
        assert finished.status_code == 200 and _events(finished)[-1].get("done") is True
        assert container.chat.active == 0

        again = await _ask(client, live.id)
        assert again.status_code == 200 and _events(again)[-1].get("done") is True
        assert container.chat.active == 0
    finally:
        state.recording, state.session_id = False, None


async def test_c41_failing_engine_lowers_the_counter(client: AsyncClient, app) -> None:
    container = app.state.container
    container.chat._llm = _GateLlm(fail=True)
    live = await _session(container.store, "recording")
    state = container.capture.state
    state.recording, state.session_id = True, live.id
    try:
        response = await _ask(client, live.id)
        assert response.status_code == 200 and _events(response)[-1].get("error")
        assert container.chat.active == 0
    finally:
        state.recording, state.session_id = False, None


async def test_c41_no_recording_behaves_as_today(client: AsyncClient, app) -> None:
    response = await _ask(client)
    assert response.status_code == 200
    assert _events(response)[-1].get("done") is True
    assert app.state.container.chat.active == 0
