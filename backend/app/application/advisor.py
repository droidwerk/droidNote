"""Conselheiro durante a gravação (spec docs/specs/advisor.md, S2 e S4).

Um laço permanente: a cada ADVISOR_TICK_S olha a gravação e, nos modos auto e quiet, grava no máximo um
comentário por regra fixa. S4: busca local nos registros de outras conversas (AdvisorRecall), uma vez por fala.
Nenhum modelo de IA é chamado aqui (bloco legal L3). Log só com ids e espécie.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from app.application import advisor_rules as rules
from app.application.advisor_recall import AdvisorRecall
from app.application.setup import advisor_kinds, advisor_max, advisor_mode
from app.core.logging import get_logger
from app.domain.models import AdvisorComment, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id

ADVISOR_TICK_S = 10.0

log = get_logger("advisor")

_RESET = object()


def _source_out(comment: AdvisorComment) -> dict[str, Any] | None:
    if comment.source_kind is None:
        return None
    started = comment.source_started_at
    return {
        "kind": comment.source_kind,
        "session_id": comment.source_session_id,
        "title": comment.source_title,
        "started_at": started.isoformat() if started else None,
        "ms": comment.source_ms,
        "url": comment.source_url,
    }


def comment_out(comment: AdvisorComment) -> dict[str, Any]:
    """Forma pública (AdvisorCommentOut): sem chave, sem citação nem id da fonte; título e data juntados na leitura."""
    return {
        "id": comment.id,
        "session_id": comment.session_id,
        "at_ms": comment.at_ms,
        "seek_ms": comment.seek_ms,
        "kind": comment.kind,
        "text": comment.text,
        "origin": comment.origin,
        "created_at": comment.created_at.isoformat(),
        "worded": comment.worded,
        "source": _source_out(comment),
    }


class AdvisorService:
    def __init__(
        self,
        store,
        bus,
        capture,
        brief,
        *,
        ui_language: Callable[[], str],
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
        recall: AdvisorRecall | None = None,
    ) -> None:
        self._store = store
        self._bus = bus
        self._capture = capture
        self._brief = brief
        self._ui_language = ui_language
        self._clock = clock
        self._wall = wall
        self._busy = False
        self._session_id: str | None = None
        self._meeting = False
        self._pending: list[TaskItem] = []
        self._last_key: object = _RESET
        self._mark = 0.0
        self._recall = recall
        self._lang: str | None = None
        self._looked: set[str] = set()  # falas já buscadas nesta gravação
        self._records: dict[str, list[rules.Record]] = {}

    async def run(self) -> None:
        while True:
            await asyncio.sleep(ADVISOR_TICK_S)
            try:
                await self.tick()
            except Exception as exc:  # o laço nunca cai; a mensagem pode ter fala, então só o tipo
                log.warning("advisor tick failed: %s", type(exc).__name__)

    def _live_session(self) -> str | None:
        state = self._capture.state
        if not state.recording or not state.session_id:
            return None
        if state.paused:
            self._last_key = _RESET  # a pausa não conta como silêncio
            self._session_id = None  # na volta, _enter relê as tarefas abertas (portão 2)
            return None
        return state.session_id

    async def _enter(self, session_id: str) -> bool:
        """Carrega uma vez por sessão: tipo de captura e tarefas abertas da série. True quando é reunião."""
        if session_id != self._session_id:
            self._session_id = session_id
            self._last_key = _RESET
            session = await self._store.get_session(session_id)
            self._meeting = session is not None and session.capture_mode == "meeting"
            self._lang = session.language if session is not None else None
            self._looked, self._records = set(), {}
            self._pending = []
            if self._meeting and self._brief is not None:
                try:
                    self._pending = list((await self._brief.for_session(session_id)).pending)
                except Exception as exc:
                    log.warning("advisor brief failed: %s", type(exc).__name__)
        return self._meeting

    def _now_ms(self, segments: list[TranscriptSegment]) -> int:
        last = segments[-1] if segments else None
        key = last.id if last else None
        now = self._clock()
        if key != self._last_key:
            self._last_key, self._mark = key, now
        return (last.end_ms if last else 0) + int((now - self._mark) * 1000)

    async def _lookup(self, session_id: str, inp: rules.RuleInput, kinds) -> rules.RuleInput:
        """Passo 5b: cada fala nova com forma de pergunta (recall) ou de afirmação com número (fact) é buscada
        uma vez por gravação. Desligadas as duas espécies, não lê nada."""
        if self._recall is None or not {"recall", "fact"} & set(kinds):
            return inp
        wanted = [
            segment
            for segment in inp.segments
            if inp.now_ms - segment.end_ms <= rules.QUESTION_LOOKBACK_MS
            and segment.id not in self._looked
            and rules.lookup_wanted(segment, kinds, self._lang)
        ]
        names = [person.name for person in await self._store.list_people()]
        if wanted:
            try:
                sources = await self._recall.load(exclude=session_id)
            except Exception as exc:
                log.warning("advisor recall failed: %s", type(exc).__name__)
                sources = None
            for segment in wanted:
                found: list[rules.Record] = []
                if sources is not None:
                    try:
                        found = await self._recall.records_for(segment.text, sources, names=names)
                    except Exception as exc:
                        log.warning("advisor recall failed: %s", type(exc).__name__)
                self._records[segment.id] = found
                self._looked.add(segment.id)
        return replace(inp, records=self._records, names=names)

    def _forget(self, candidate: rules.Candidate) -> None:
        """Insert recusado: a fonte mudou ou saiu. A fala volta a ser buscada no próximo tique."""
        segment_id = candidate.key.split(":", 1)[1]
        self._records.pop(segment_id, None)
        self._looked.discard(segment_id)

    async def _input(self, session_id: str, *, asked: bool) -> rules.RuleInput:
        segments = await self._store.list_segments(session_id)
        self_id = await self._store.get_setting("self_person_id") or ""
        owner = bool(self_id) and await self._store.get_person(self_id) is not None

        def mine(segment: TranscriptSegment) -> bool:
            return segment.speaker_id == self_id if owner else segment.source == "mic"

        end = self._capture.planned_end
        left = (end - self._wall()).total_seconds() / 60 if end is not None else None
        return rules.RuleInput(
            segments=segments,
            now_ms=self._now_ms(segments),
            mine=mine,
            can_tell_user=not self._capture.state.mic_only or owner,
            pending=self._pending,
            minutes_left=left,
            asked=asked,
            lang=self._lang or "",
        )

    async def _store_comment(
        self, session_id: str, candidate: rules.Candidate, *, at_ms: int, origin: str
    ) -> AdvisorComment | None:
        """Grava pelo insert guardado e relê pela leitura que junta a origem (título e data de hoje). None quando
        nada foi gravado ou quando a origem foi para a lixeira entre o insert e a leitura (sem evento)."""
        record = candidate.record
        comment = AdvisorComment(
            id=new_id(),
            session_id=session_id,
            at_ms=at_ms,
            kind=candidate.kind,
            text=rules.render(candidate, self._ui_language()),
            dedupe_key=candidate.key,
            origin=origin,
            created_at=self._wall(),
            seek_ms=candidate.seek_ms,
            source_kind=record.kind if record else None,
            source_session_id=record.session_id if record else None,
            source_id=record.source_id if record else None,
            source_ms=record.ms if record else None,
            quote=str(candidate.params.get("quote")) if record else None,
        )
        if not await self._store.add_advisor_comment(comment, source_text=candidate.source):
            if record is not None:
                self._forget(candidate)
            return None  # outro tique ganhou a chave, ou a fonte mudou ou saiu
        log.info("advisor comment session=%s kind=%s origin=%s", session_id, comment.kind, origin)
        return next((row for row in await self._store.list_advisor_comments(session_id) if row.id == comment.id), None)

    async def tick(self) -> AdvisorComment | None:
        mode = await advisor_mode(self._store)
        if mode not in ("auto", "quiet"):
            return None
        session_id = self._live_session()
        if session_id is None or not await self._enter(session_id):
            return None
        if self._capture.asr_busy() or self._busy:
            return None
        self._busy = True
        try:
            kinds = await advisor_kinds(self._store)
            inp = await self._lookup(session_id, await self._input(session_id, asked=False), kinds)
            history = await self._store.list_advisor_history(session_id)
            chosen = rules.pick(
                rules.candidates(inp),
                history,
                kinds=kinds,
                max_total=await advisor_max(self._store),
                now_ms=inp.now_ms,
            )
            if chosen is None:
                return None
            comment = await self._store_comment(session_id, chosen, at_ms=inp.now_ms, origin="rule")
            if comment is not None:
                await self._publish(comment, silent=mode == "quiet")
            return comment
        finally:
            self._busy = False

    async def check_now(self) -> list[AdvisorComment]:
        """Pedido da pessoa ("O que vale notar agora?"): até três, sem teto, sem modelo."""
        session_id = self._live_session()
        if session_id is None or not await self._enter(session_id) or self._busy:
            return []
        self._busy = True
        try:
            kinds = await advisor_kinds(self._store)
            if self._capture.asr_busy():  # transcrição atrasada: só o que não depende da fala recente
                kinds = [kind for kind in kinds if kind in ("task", "time")]
            inp = await self._lookup(session_id, await self._input(session_id, asked=True), kinds)
            history = await self._store.list_advisor_history(session_id)
            out = []
            for candidate in rules.pick_asked(rules.candidates(inp), history, kinds=kinds):
                comment = await self._store_comment(session_id, candidate, at_ms=inp.now_ms, origin="asked")
                if comment is not None:
                    await self._publish(comment, silent=True)
                    out.append(comment)
            return out
        finally:
            self._busy = False

    async def _publish(self, comment: AdvisorComment, *, silent: bool) -> None:
        await self._bus.publish(
            {"type": "advisor", "session_id": comment.session_id, "silent": silent, "comment": comment_out(comment)}
        )
