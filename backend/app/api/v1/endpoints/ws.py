from __future__ import annotations

import asyncio

from fastapi import WebSocket, WebSocketDisconnect

from app.api.v1.deps import get_container
from app.application.advisor import comment_out
from app.application.setup import advisor_mode
from app.core.config import get_settings
from app.schemas.api import AdvisorStatusOut

from fastapi import APIRouter

router = APIRouter(tags=["realtime"])

HELLO_COMMENTS_MAX = 20


async def hello_payload(container) -> dict:
    state = container.capture.state
    mode = await advisor_mode(container.store)
    advisor: dict = {"mode": mode, "session_id": None, "comments": []}
    if state.recording and state.session_id and mode != "off":
        # Pedidos não têm teto: a lista é cortada aqui (os 20 mais novos, em ordem de at_ms).
        rows = (await container.store.list_advisor_comments(state.session_id))[-HELLO_COMMENTS_MAX:]
        advisor = {"mode": mode, "session_id": state.session_id, "comments": [comment_out(c) for c in rows]}
    # Sempre presente (B2.7): o schema fecha o que faltar e derruba chave estranha.
    raw = await container.advisor.status() if container.advisor is not None else {}
    advisor["status"] = AdvisorStatusOut.model_validate(raw).model_dump()
    return {
        "type": "hello",
        "recording": state.recording,
        "session_id": state.session_id,
        "started_at": state.started_at.isoformat() if state.started_at else None,
        "paused": state.paused,
        "paused_ms": state.paused_ms,
        "paused_at": state.paused_at.isoformat() if state.paused_at else None,
        # Janela aberta depois da pergunta ainda recebe o alerta pendente.
        "idle_alert": container.capture.idle_alert,
        "advisor": advisor,
    }


@router.websocket("/ws/transcript")
async def transcript_socket(websocket: WebSocket, token: str | None = None) -> None:
    from app.main import ALLOWED_ORIGINS

    # Navegador sempre manda Origin: página de outro site não abre o socket nem com o token.
    # Sem Origin (cliente fora do navegador) o token continua sendo a barreira.
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in ALLOWED_ORIGINS:
        await websocket.close(code=4403)
        return
    expected = get_settings().token
    provided = token or websocket.headers.get("X-DroidNote-Token")
    if not provided or provided != expected:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    container = get_container(websocket.app)
    queue = await container.bus.subscribe()

    async def until_closed() -> None:
        # Só a leitura percebe o fechamento (do cliente, ou do uvicorn no SIGTERM):
        # sem ela o handler fica preso no queue.get() e o motor não sai.
        try:
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass
        finally:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(None)  # acorda o envio para encerrar

    reader = asyncio.create_task(until_closed())
    try:
        await websocket.send_json(await hello_payload(container))
        while (event := await queue.get()) is not None:
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        reader.cancel()
        await container.bus.unsubscribe(queue)
