"""Dublês do Conselheiro para os testes de serviço: captura, relógio, modelo e pesquisa falsos.

O caminho da resposta de fora saiu; o parceiro de reunião é testado em test_advisor_partner.py. Sem modelo e sem rede:
FakeLlm e FakeWeb gravam o que recebem. Dados inventados.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace


from app.application.advisor import AdvisorService
from app.application.bus import EventBus
from app.application.capture import CaptureState
from app.domain.models import AdvisorComment, Session, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

QUESTION = "O Arquivo Norte permite um índice maior que 1 GB?"
GOOD = '{"geral": true, "sei": true, "resposta": "O limite depende do plano."}'
ROOT = Path(__file__).resolve().parents[2]
WEB_GOOD = json.loads((Path(__file__).parent / "fixtures" / "advisor_web" / "good.json").read_text("utf-8"))
WEB_URL = "https://support.google.com/mail/answer/6584?hl=pt-br-419"
SEM_RESPOSTA = {
    "output": [
        {"type": "web_search_call", "action": {"sources": [{"url": "https://learn.example.com/a"}]}},
        {"type": "message", "content": [{"text": "SEM_RESPOSTA", "annotations": [
            {"type": "url_citation", "url": "https://learn.example.com/a"}]}]},
    ]
}


def _plain(answer: str) -> str:
    return json.dumps({"geral": True, "sei": True, "resposta": answer})


class FakeCapture:
    def __init__(self, session_id: str) -> None:
        self.state = CaptureState(recording=True, session_id=session_id)
        self.planned_end = None
        self.busy_after: int | None = None
        self.checks = 0

    def asr_busy(self) -> bool:
        self.checks += 1
        return self.busy_after is not None and self.checks > self.busy_after


class FakeBrief:
    async def for_session(self, session_id: str):
        return SimpleNamespace(pending=[])


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class FakeLlm:
    def __init__(self, answers=(GOOD,), provider: str = "neste_pc") -> None:
        self.provider = provider
        self.answers = list(answers)
        self.calls: list[dict] = []
        self.delay = 0.0
        self.cancelled = False
        self.on_call = None

    async def generate_json(
        self, prompt: str, *, system: str | None = None, max_tokens: int | None = None, reasoning: str | None = None
    ) -> str:
        self.calls.append({"prompt": prompt, "system": system, "max_tokens": max_tokens, "reasoning": reasoning})
        if self.on_call:
            await self.on_call()
        if self.delay:
            try:
                await asyncio.sleep(self.delay)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeWeb:
    model = "gpt-6-luna"

    def __init__(self, payloads=(WEB_GOOD,), store=None) -> None:
        self.payloads = list(payloads)
        self.calls: list[dict] = []
        self.delay = 0.0
        self.cancelled = False
        self.store = store
        self.usage_seen: list[dict] = []

    async def responses(self, body: dict) -> dict:
        self.calls.append(body)
        try:
            if self.store is not None:
                self.usage_seen.append(json.loads(await self.store.get_setting("advisor_web_usage")))
            if self.delay:
                await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        payload = self.payloads[min(len(self.calls), len(self.payloads)) - 1]
        if isinstance(payload, Exception):
            raise payload
        return payload


async def _setup(tmp_path, *, path="cloud", answers=(GOOD,), payloads=(WEB_GOOD,), heavy=False, ui="pt",
                 lines=((QUESTION, 5000, 10000, "loopback"),), active=0, store=None, session=None):
    if store is None:
        store = SqliteStore(tmp_path / "db.sqlite")
        await store.initialize()
    if session is None:
        session = Session(id=new_id(), title="ZZ-TITLE-MARK", started_at=datetime.now(tz=UTC), ended_at=None,
                          status="recording", capture_mode="meeting", language="pt")
        await store.create_session(session)
        for text, start, end, source in lines:
            await store.add_segment(TranscriptSegment(
                id=new_id(), session_id=session.id, start_ms=start, end_ms=end, text=text,
                speaker_cluster="v9" if source == "mic" else "v1", source=source))
    await store.set_setting("advisor_mode", "auto")
    await store.set_setting("advisor_max", "10")
    provider = "neste_pc" if path == "local" else "openai"
    if path in ("cloud", "web"):
        await store.set_setting("asr_api_key", "sk-test-invented")
        await store.set_setting("openai_disclaimer_accepted", "1")
    if path == "web":
        await store.set_setting("advisor_web", "1")
    llm = FakeLlm(answers, provider)
    web = FakeWeb(payloads, store)
    bus = EventBus()
    capture = FakeCapture(session.id)
    clock = Clock()
    chat = SimpleNamespace(active=active)
    service = AdvisorService(store, bus, capture, FakeBrief(), ui_language=lambda: ui, clock=clock, llm=llm,
                             web=web, chat=chat, heavy=lambda: heavy)
    queue = await bus.subscribe()
    return SimpleNamespace(store=store, session=session, llm=llm, web=web, capture=capture, clock=clock,
                           service=service, queue=queue, chat=chat)


async def _fire(env, seconds: float = 45) -> object:
    await env.service.tick()
    env.clock.t += seconds
    return await env.service.tick()


async def _ask(env, text: str, end_ms: int, *, source: str = "loopback", cluster: str = "v1") -> None:
    """Uma pergunta nova, da mesma voz (não responde as anteriores), e o tique 45 s depois."""
    await env.store.add_segment(TranscriptSegment(
        id=new_id(), session_id=env.session.id, start_ms=end_ms - 3000, end_ms=end_ms, text=text,
        speaker_cluster=cluster, source=source))
    await _fire(env)


async def _comments(env) -> list[AdvisorComment]:
    return await env.store.list_advisor_comments(env.session.id)
