"""Conselheiro durante a gravação.

Um laço permanente: a cada ADVISOR_TICK_S olha a gravação e, nos modos auto e quiet, grava no máximo um comentário
por tique. Avisos fixos (tarefa, tempo, tempo de fala) saem de regras locais. O parceiro de reunião consulta o
modelo só quando um gatilho local dispara (pergunta a quem usa o app, hesitação, dado checável, pergunta aberta,
pedido, varredura), com contexto mascarado, e a resposta só vira comentário se passar nos portões em código.
Log só com ids, espécie, gatilho e resultado; nunca fala, resposta, estado da reunião ou endereço.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.application import advisor_rules as rules
from app.application import advisor_web
from app.application.advisor_recall import AdvisorRecall
from app.application.documents_pick import talk_chunks
from app.application.prompts import (
    PARTNER_DOC_CHARS,
    advisor_partner_prompt,
    advisor_partner_system,
    advisor_style,
)
from app.application.setup import advisor_available, advisor_kinds, advisor_mode
from app.application.setup import advisor_style as stored_style
from app.application.summarize import voice_label
from app.application.tasks import task_key
from app.core.logging import get_logger
from app.domain.models import AdvisorComment, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id

ADVISOR_TICK_S = 10.0
FAILS_MAX = 3  # falhas seguidas (erro ou tempo) desligam o parceiro na gravação
# Parceiro de reunião. Lidos no módulo na hora da chamada (os testes trocam).
PARTNER_CALLS_MAX = 120  # por gravação
PARTNER_MAX_TOKENS = 1_200  # max_completion_tokens conta também o raciocínio
PARTNER_BUDGET_S = 15.0
PARTNER_ASKED_BUDGET_S = 20.0  # pergunta a quem usa o app e "Ponto de apoio"
PARTNER_WEB_TOTAL_S = 35.0  # "Ponto de apoio" com pesquisa: as duas chamadas juntas
PARTNER_MEETINGS_MAX = 6
PARTNER_MEETING_CHARS = 400
PARTNER_TASKS_MAX = 5
PARTNER_SHOWN_MAX = 4
PARTNER_DOCS = 4
WINDOW_MS = 480_000  # últimos 8 minutos de transcrição no prompt
SWEEP_EVERY_MS = 180_000
SWEEP_MIN_WORDS = 80
CHECK_NOW_WAIT_S = 5.0  # "Ponto de apoio" com um tique rodando: espera por ele; depois disso, vazio
# Teto atingido: o status diz por quê (uma vez) e as espécies saem dos candidatos da gravação.
ASIDE = {code: rules.PARTNER_KINDS for code in ("capped:partner", "capped:fails", "capped:day")}
_TIPO = {"decision": "decisão", "minutes": "ata", "task": "tarefa", "segment": "fala"}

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
        "relevant": comment.relevant,
    }


@dataclass
class _Context:
    """O que uma consulta mandou e o mapa local de volta: token da fonte -> registro ou documento."""

    prompt: str
    recent: list[str]
    meetings: dict[str, rules.Record] = field(default_factory=dict)  # "reuniao1" -> registro
    docs: dict[str, tuple[str, str]] = field(default_factory=dict)  # "doc1" -> (id do documento, trecho cru)
    labels: dict[str, str] = field(default_factory=dict)  # token -> rótulo na tela (nome do documento, data)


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
        llm=None,
        web=None,
        chat=None,
        heavy: Callable[[], bool] = lambda: False,
    ) -> None:
        self._store = store
        self._bus = bus
        self._capture = capture
        self._brief = brief
        self._ui_language = ui_language
        self._clock = clock
        self._wall = wall
        self._lock = asyncio.Lock()  # um tique ou um "Ponto de apoio" por vez: nunca duas chamadas juntas
        self._session_id: str | None = None
        self._meeting = False
        self._pending: list[TaskItem] = []
        self._outbound: list[TaskItem] = []  # as de _pending que podem ir ao modelo (idioma coberto)
        self._last_key: object = _RESET
        self._mark = 0.0
        self._recall = recall
        self._lang: str | None = None
        self._llm = llm
        self._web = web
        self._chat = chat
        self._heavy = heavy
        self._new_recording(None)
        self._feedback: list[AdvisorComment] = []
        self._feedback_stale = True  # lido no próximo tique; feedback_changed() marca de novo
        self._learned = rules.Learned()  # o que o Sim e o Não ensinam, função pura das linhas lidas
        self._sent: dict[str, Any] | None = None  # último status publicado

    def _new_recording(self, session_id: str | None) -> None:
        """Estado da gravação: tudo que limita custo ou repetição. A pausa não zera; só um id novo."""
        self._counted, self._fails = session_id, 0
        self._partner_calls = 0
        self._web_calls = 0  # counts.web_session
        self._partner_tried: set[str] = set()  # falas que já custaram uma consulta (ou foram desistidas)
        self._sweep_ms = 0
        self._sweep_words = 0
        self._state: dict[str, object] = {}  # estado da reunião: só memória, nunca log, status, evento ou banco
        self._masks = rules.Masks()  # [Pn] estável na gravação; o mapa de volta nunca sai do PC
        self._last: dict[str, Any] | None = None
        self._aside: set[str] = set()  # espécies com teto atingido (ASIDE)

    async def available(self) -> str:
        """Portão do Conselheiro: "ok" só com OpenAI, chave e aviso aceito."""
        return await advisor_available(self._store, getattr(self._llm, "provider", "neste_pc"))

    def feedback_changed(self) -> None:
        """Voto ou reset: o próximo tique (e a próxima chamada de modelo) relê as respostas."""
        self._feedback_stale = True

    async def _read_feedback(self) -> None:
        if not self._feedback_stale:
            return
        self._feedback_stale = False  # antes do await: um voto durante a leitura marca de novo
        try:
            self._feedback = await self._store.list_advisor_feedback()
        except Exception:
            self._feedback_stale = True
            raise
        self._learned = rules.learned(self._feedback)

    def _note(self, kind: str, code: str, at_ms: int) -> None:
        """Último resultado da gravação no status: só espécie, código e tempo. O mesmo resultado de novo (um código
        que dura, a cada tique) não muda o status: o motivo vai à tela uma vez."""
        self._aside.update(ASIDE.get(code, ()))
        if self._last is not None and self._last["kind"] == kind and self._last["code"] == code:
            return
        self._last = {"kind": kind, "code": code, "at_ms": at_ms}

    async def status(self) -> dict[str, Any]:
        """Objeto de status: códigos e números, nunca texto, endereço, título, pessoa ou estado da reunião."""
        today = self._wall().astimezone().date().isoformat()
        web_on = self._web is not None and await self._store.get_setting("advisor_web") == "1"
        out = {
            "available": await self.available(),
            "web": "on" if web_on else "off",
            "last": self._last,
            "counts": {
                "partner": self._partner_calls,
                "web_session": self._web_calls,
                "web_day": advisor_web.used_today(await self._store.get_setting("advisor_web_usage"), today=today,
                                                  key="day_n", cap=advisor_web.WEB_DAY_MAX),
                "day": advisor_web.used_today(await self._store.get_setting("advisor_usage"), today=today, key="n",
                                              cap=advisor_web.ADVISOR_DAY_CALLS_MAX),
            },
            "caps": {
                "partner": PARTNER_CALLS_MAX,
                "web_session": advisor_web.WEB_SESSION_MAX,
                "web_day": advisor_web.WEB_DAY_MAX,
                "day": advisor_web.ADVISOR_DAY_CALLS_MAX,
            },
        }
        if self._sent is None:
            self._sent = out  # a primeira leitura (o hello) é a base: PUT que nada muda não publica
        return out

    async def publish_status(self) -> None:
        """Evento de status só quando muda em relação ao último publicado ou lido."""
        current = await self.status()
        if current == self._sent:
            return
        self._sent = current
        state = self._capture.state
        await self._bus.publish(
            {"type": "advisor", "session_id": state.session_id if state.recording else None, "status": current}
        )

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
            self._state = {}  # gravação parada: o estado da reunião some
            return None
        if state.paused:
            self._last_key = _RESET  # a pausa não conta como silêncio
            self._session_id = None  # na volta, _enter relê as tarefas abertas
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
            if session_id != self._counted:  # a pausa não zera os tetos da gravação
                self._new_recording(session_id)
            self._pending, self._outbound = [], []
            if self._meeting and self._brief is not None:
                try:
                    self._pending = list((await self._brief.for_session(session_id)).pending)
                    self._outbound = await self._sendable(self._pending)
                except Exception as exc:
                    log.warning("advisor brief failed: %s", type(exc).__name__)
        return self._meeting

    async def _sendable(self, tasks: list[TaskItem]) -> list[TaskItem]:
        """Tarefa da série só sai com o idioma da reunião dela em pt, en ou es; sem reunião ou sem idioma, fica."""
        langs = {}
        for sid in {t.session_id for t in tasks if t.session_id}:
            session = await self._store.get_session(sid)
            langs[sid] = session.language if session is not None else None
        return [t for t in tasks if rules.record_lang(None, langs.get(t.session_id)) is not None]

    def _now_ms(self, segments: list[TranscriptSegment]) -> int:
        last = segments[-1] if segments else None
        key = last.id if last else None
        now = self._clock()
        if key != self._last_key:
            self._last_key, self._mark = key, now
        return (last.end_ms if last else 0) + int((now - self._mark) * 1000)

    async def _spend_day(self) -> bool:
        """Conta uma chamada de modelo no teto do dia, antes do await. False: teto (ou valor que não lê)."""
        today = self._wall().astimezone().date().isoformat()
        usage = advisor_web.spend_day(await self._store.get_setting("advisor_usage"), today=today)
        if usage is None:
            return False
        await self._store.set_setting("advisor_usage", usage)
        return True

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
            names=[person.name for person in await self._store.list_people()],
            lang=self._lang or "",
        )

    # ------------------------------------------------------------------ gatilhos

    async def _addressed(self, inp: rules.RuleInput) -> TranscriptSegment | None:
        """T1: a pergunta nova de outra pessoa para quem usa o app (nome, nome mal transcrito ou "você")."""
        if not inp.can_tell_user:
            return None
        self_id = await self._store.get_setting("self_person_id") or ""
        person = await self._store.get_person(self_id) if self_id else None
        tokens = rules.self_tokens(person.name) if person is not None else frozenset()
        others = [name for name in inp.names if person is None or task_key(name) != task_key(person.name)]
        segment = rules.addressed_to_user(inp.segments, inp.mine, tokens, inp.now_ms, others)
        if segment is None or segment.id in self._partner_tried or rules.small_talk(segment.text, inp.names):
            return None
        return segment

    async def _triggers(self, inp: rules.RuleInput) -> list[rules.Trigger]:
        """T1, T2, T3, T4 e T6 que valem agora, na ordem de prioridade (T5 é o botão)."""
        found: list[rules.Trigger] = []
        t1 = await self._addressed(inp)
        if t1 is not None:
            found.append(rules.Trigger("pergunta_para_voce", t1, t1.id))
        recent = [
            s for s in reversed(inp.segments)
            if inp.now_ms - s.end_ms <= rules.RECENT_MS and s.id not in self._partner_tried
        ]
        t2 = next((s for s in recent if inp.can_tell_user and inp.mine(s) and rules.hesitation(s.text)), None)
        if t2 is not None:
            found.append(rules.Trigger("hesitacao", t2, t2.id))
        t3 = next((s for s in recent if rules.checkable(s.text)), None)
        if t3 is not None:
            found.append(rules.Trigger("afirmacao", t3, t3.id))
        t4 = next((q for q in rules._unanswered(inp, mine_too=False, wait_ms=rules.OPEN_WAIT_MS)
                   if q.id not in self._partner_tried and not rules.small_talk(q.text, inp.names, group=True)), None)
        if t4 is not None:
            found.append(rules.Trigger("pergunta_aberta", t4, t4.id))
        words = sum(rules._word_count(s.text) for s in inp.segments)
        if inp.segments and inp.now_ms - self._sweep_ms >= SWEEP_EVERY_MS and words - self._sweep_words >= SWEEP_MIN_WORDS:
            found.append(rules.Trigger("varredura", None, f"sweep:{inp.segments[-1].id}"))
        return found

    def _sweep_done(self, inp: rules.RuleInput) -> None:
        self._sweep_ms = inp.now_ms
        self._sweep_words = sum(rules._word_count(s.text) for s in inp.segments)

    def _paced(self, trigger: rules.Trigger, inp: rules.RuleInput, history, kinds) -> frozenset[str]:
        """Espécies que este gatilho ainda pode mostrar agora: ligadas, fora do teto e com vaga no ritmo. T1 só
        respeita os 30 s desde o último comentário."""
        possible = [k for k in rules.trigger_kinds(trigger.token) if k in kinds and k not in self._aside]
        if trigger.token == "pergunta_para_voce":
            return frozenset(possible) if rules.room(history, now_ms=inp.now_ms, burst=False) else frozenset()
        return frozenset(
            k for k in possible
            if rules.pick([rules.Candidate(k, f"{k}:{trigger.key}", {})], history, kinds=kinds, now_ms=inp.now_ms,
                          pace=self._learned.pace)
        )

    # ------------------------------------------------------------------ contexto

    async def _labels(self, window: list[TranscriptSegment], inp: rules.RuleInput) -> list[str]:
        """Quem fala, para o prompt: [VOCÊ] ou [Pn] estável na gravação, nunca o nome."""
        people = {person.id: person.name for person in await self._store.list_people()}
        self_name = people.get(await self._store.get_setting("self_person_id") or "", "")
        key = task_key(self_name) if self_name else "self"
        self._masks.people.setdefault(key, 0)
        self._masks.back.setdefault("[VOCÊ]", self_name or "Você")
        self._masks.me = rules.self_tokens(self_name) if self_name else frozenset()
        out = []
        for segment in window:
            name = people.get(segment.speaker_id or "", "")
            if inp.mine(segment):
                out.append("[VOCÊ]")
            elif name:
                out.append(self._masks.person(task_key(name), name))
            else:
                voice = segment.speaker_cluster or segment.source or "?"
                shown = voice_label(segment.speaker_cluster, segment.language) if segment.speaker_cluster else "?"
                out.append(self._masks.person(f"voice:{voice}", shown or "?"))
        return out

    async def _documents(
        self, session_id: str, window: list[TranscriptSegment], inp: rules.RuleInput, ctx: _Context,
        focus: TranscriptSegment | None,
    ) -> list[str]:
        """Até PARTNER_DOCS trechos dos documentos da gravação e dos chats focados nela, pelo assunto: com gatilho,
        pela fala dele e pelos últimos 2 minutos; sem, pela janela inteira. Mascarados como a fala; o nome do
        documento não sai ([doc1])."""
        documents = list(await self._store.list_documents(session_id=session_id))
        for chat in await self._store.list_chats():
            if chat.focus_session_id == session_id:
                documents += await self._store.list_documents(chat_id=chat.id)
        names = {item.id: item.name.rsplit(".", 1)[0] for item in documents}
        question = ""
        if focus is not None:
            question = rules.untag(focus.text)
            window = [s for s in window if inp.now_ms - s.end_ms <= rules.RECENT_MS]
        out = []
        for chunk in await talk_chunks(self._store, list(names), window, PARTNER_DOCS, question):
            if rules.sensitive(chunk.text):
                continue
            head = self._masks.value("doc", names[chunk.document_id])
            body = rules.mask_outbound(chunk.text[:PARTNER_DOC_CHARS], inp.names, inp.lang, self._masks)
            token = head.strip("[]")
            ctx.docs.setdefault(token, (chunk.document_id, chunk.text))
            ctx.labels[token] = names[chunk.document_id]
            out.append(f"{head}: {body}")
        return out

    async def _meetings(self, session_id: str, query: str, inp: rules.RuleInput, ctx: _Context) -> list[str]:
        """Até PARTNER_MEETINGS_MAX registros de outras reuniões: só tipo, data e texto mascarado. Título, pasta e
        quem falou ficam no PC; o token [reuniaoN] volta ao registro pelo mapa local."""
        if self._recall is None:
            return []
        try:
            sources = await self._recall.load(exclude=session_id, learned=self._learned)
            found = await self._recall.records_for(query, sources, names=inp.names)
        except Exception as exc:
            log.warning("advisor recall failed: %s", type(exc).__name__)
            return []
        # O filtro de dado sensível só conhece pt, en e es: registro de outra língua, ou sem língua, não sai.
        found = [r for r in found if not self._learned.blocks(r) and not rules.sensitive(r.text)
                 and rules.record_lang(r.lang, None) is not None]
        ranked = rules.rank_meetings(query, found, inp.names, df=sources.df, docs=sources.docs,
                                     limit=PARTNER_MEETINGS_MAX)
        out = []
        for n, record in enumerate(ranked, start=1):
            token = f"reuniao{n}"
            date = record.started_at.astimezone().strftime("%d/%m/%Y")
            text = rules._one_line(rules.mask_outbound(record.text, inp.names, inp.lang, self._masks),
                                   PARTNER_MEETING_CHARS)
            ctx.meetings[token] = record
            ctx.labels[token] = date
            out.append(f"[{token}] {date} {_TIPO.get(record.kind, 'fala')}: {text}")
        return out

    def _masked(self, texts, inp: rules.RuleInput, limit: int) -> list[str]:
        kept = [rules.mask_outbound(text, inp.names, inp.lang, self._masks) for text in texts
                if not rules.sensitive(text)]
        return [text for text in kept if text][-limit:]

    async def _context(
        self, session_id: str, inp: rules.RuleInput, trigger: rules.Trigger, history
    ) -> _Context | None:
        """Monta a consulta. None: nada da conversa pode sair."""
        window = [s for s in inp.segments if inp.now_ms - s.end_ms <= WINDOW_MS
                  and rules.record_lang(s.language, inp.lang) is not None]  # fala fora de pt, en e es não sai
        labels = await self._labels(window, inp)  # antes dos documentos: registra quem é [VOCÊ]
        focus = trigger.segment
        ctx = _Context(prompt="", recent=[])
        documents = await self._documents(session_id, window, inp, ctx, focus)
        last = " ".join(s.text for s in window if inp.now_ms - s.end_ms <= rules.RECENT_MS)
        query = f"{rules.untag(focus.text)} {last}" if focus is not None else last
        meetings = await self._meetings(session_id, query, inp, ctx)
        shown = [c.text for c in history if c.kind in rules.PARTNER_KINDS][-PARTNER_SHOWN_MAX:]
        instructions, _tone, _length = await stored_style(self._store)
        prompt, sent = advisor_partner_prompt(
            window, labels=labels, now_ms=inp.now_ms, trigger=trigger.token,
            trigger_id=focus.id if focus is not None else None, names=inp.names, lang=inp.lang, masks=self._masks,
            state=rules.render_state(self._state), documents=documents, meetings=meetings,
            tasks=self._masked([t.text for t in self._outbound], inp, PARTNER_TASKS_MAX),
            shown=self._masked(shown, inp, PARTNER_SHOWN_MAX), instructions=instructions,
        )
        if not sent:
            return None
        ctx.prompt = prompt
        ctx.recent = [
            text for i, text in sent
            if inp.now_ms - window[i].end_ms <= rules.RECENT_MS and window[i].id != (focus.id if focus else None)
        ]
        return ctx

    # ------------------------------------------------------------------ a consulta

    async def _partner(
        self, session_id: str, inp: rules.RuleInput, trigger: rules.Trigger, kinds: frozenset[str], history, *,
        origin: str,
    ) -> AdvisorComment | None:
        """Uma consulta ao modelo (mais uma pesquisa, se ele pedir) para um gatilho. Pulo (`skipped:*`) não gasta a
        fala; a partir do envio ela não volta, também com erro ou tempo esgotado."""
        asked = trigger.token in ("pergunta_para_voce", "pedido")
        # Gravação em "auto" não tem idioma na sessão: vale o detectado na fala (a do gatilho ou a última).
        spoken = trigger.segment or (inp.segments[-1] if inp.segments else None)
        code = ""
        if self._capture.asr_busy():
            code = "skipped:asr_busy"
        elif getattr(self._chat, "active", 0):
            code = "skipped:chat_active"
        elif rules.record_lang(spoken.language if spoken else None, inp.lang) is None:
            code = "skipped:lang"  # o filtro de dado sensível só conhece pt, en e es
        elif self._fails >= FAILS_MAX:
            code = "capped:fails"
        elif self._partner_calls >= PARTNER_CALLS_MAX:
            code = "capped:partner"
        if code:
            self._note("partner", code, inp.now_ms)
            return None
        self._spend(trigger, inp)
        if trigger.segment is not None and rules.sensitive(trigger.segment.text):
            self._note("partner", "partner:sensitive", inp.now_ms)
            return None
        ctx = await self._context(session_id, inp, trigger, history)
        if ctx is None:
            self._note("partner", "partner:empty", inp.now_ms)
            return None
        if not await self._spend_day():
            self._note("partner", "capped:day", inp.now_ms)
            return None
        locale = self._ui_language()
        _instructions, tone, length = await stored_style(self._store)
        tuning: dict[str, Any] = {"max_tokens": PARTNER_MAX_TOKENS}
        if getattr(self._llm, "is_cloud", False):  # só o roteador do app sabe o motor; teste e Ollama não
            tuning["reasoning"] = "low"
        check = rules.PartnerCtx(
            trigger=trigger.token, kinds=kinds, masks=self._masks, sources=ctx.labels, recent=ctx.recent,
            shown=self._masked([c.text for c in history if c.kind in rules.PARTNER_KINDS], inp, PARTNER_SHOWN_MAX),
            locale=locale, names=inp.names,
        )
        self._partner_calls += 1
        start = self._clock()
        partner = None
        try:
            raw = await asyncio.wait_for(
                self._llm.generate_json(ctx.prompt, system=advisor_partner_system(locale, tone, length), **tuning),
                PARTNER_ASKED_BUDGET_S if asked else PARTNER_BUDGET_S,
            )
        except TimeoutError:
            self._fails += 1
            code = "timeout"
        except Exception:  # a mensagem pode repetir a conversa: só o código
            self._fails += 1
            code = "error"
        else:
            self._fails = 0
            state = rules.read_state(raw, inp.names, inp.lang, self._masks)
            if state is not None:
                self._state = state
            partner, code = rules.read_partner(raw, check)
        url = None
        if partner is not None and partner.action == "pesquisar":
            spent = self._clock() - start
            budget = max(1.0, PARTNER_WEB_TOTAL_S - spent) if trigger.token == "pedido" else advisor_web.WEB_BUDGET_S
            partner, url, code = await self._search(session_id, inp, partner, check, tone, length, budget)
        ms = int((self._clock() - start) * 1000)
        comment = None
        if partner is not None:
            comment = await self._store_partner(session_id, inp, trigger, partner, ctx, url, origin=origin)
            code = "shown" if comment is not None else "partner:stored"
        log.info("advisor call session=%s kind=partner trigger=%s outcome=%s ms=%d", session_id, trigger.token, code,
                 ms)
        self._note("partner", code, inp.now_ms)
        return comment

    def _spend(self, trigger: rules.Trigger, inp: rules.RuleInput) -> None:
        """Antes do await: a fala (ou a varredura) nunca custa duas consultas."""
        if trigger.token == "varredura":
            self._sweep_done(inp)
        elif trigger.segment is not None:
            self._partner_tried.add(trigger.segment.id)

    async def _search(
        self, session_id: str, inp: rules.RuleInput, partner: rules.Partner, check: rules.PartnerCtx, tone: str,
        length: str, budget: float,
    ) -> tuple[rules.Partner | None, str | None, str]:
        """O modelo pediu um fato público de fora. Sai só a pergunta reescrita, se passar no portão de saída e não
        tiver token de máscara; a resposta passa pelos mesmos portões do texto. Sem pesquisa ligada: silêncio."""
        if self._web is None or await self._store.get_setting("advisor_web") != "1":
            return None, None, "partner:silent"
        locale = self._ui_language()
        ask, _why = rules.outbound_question_why(partner.query, lang=locale, names=inp.names)
        if ask is None or re.search(r"\[[^\[\]]*\]", partner.query):
            return None, None, "web:gate"
        today = self._wall().astimezone().date().isoformat()
        usage = advisor_web.spend(await self._store.get_setting("advisor_web_usage"), today=today,
                                  session_id=session_id)
        if usage is None:
            return None, None, ("capped:web_session" if self._web_calls >= advisor_web.WEB_SESSION_MAX
                                else "capped:web_day")
        if not await self._spend_day():
            return None, None, "capped:day"
        await self._store.set_setting("advisor_web_usage", usage)  # contado antes do await
        self._web_calls += 1
        try:
            body = advisor_web.build_request(ask, model=self._web.model, **advisor_style(locale, tone, length))
            payload = await asyncio.wait_for(self._web.responses(body), budget)
        except TimeoutError:
            self._fails += 1
            return None, None, "web:timeout"
        except Exception:  # a mensagem pode ter a pergunta: só o código
            self._fails += 1
            return None, None, "web:error"
        got, why = advisor_web.read_answer_why(payload, locale=locale, names=inp.names)
        if got is None:
            return None, None, f"web:{why}"
        masked = rules.mask_outbound(got.text, inp.names, inp.lang, self._masks)
        code = rules.partner_text_code(masked, "responder", check, sourced=True)
        if not code and partner.kind not in check.kinds:
            code = "partner:off"
        if code:
            return None, None, code
        return rules.Partner(partner.action, partner.kind, got.text), got.url, ""

    async def _store_partner(
        self, session_id: str, inp: rules.RuleInput, trigger: rules.Trigger, partner: rules.Partner, ctx: _Context,
        url: str | None, *, origin: str,
    ) -> AdvisorComment | None:
        """Fonte principal: reuniaoN > docN > endereço da web > conversa (sem fonte)."""
        meeting = next((ctx.meetings[t] for t in partner.sources if t in ctx.meetings), None)
        doc = next((ctx.docs[t] for t in partner.sources if t in ctx.docs), None)
        source: dict[str, Any] = {}
        source_text = None
        if meeting is not None:
            source = {"source_kind": meeting.kind, "source_session_id": meeting.session_id,
                      "source_id": meeting.source_id, "source_ms": meeting.ms, "quote": rules._one_line(meeting.text)}
            source_text = meeting.raw
        elif doc is not None:
            source = {"source_kind": "document", "source_session_id": session_id, "source_id": doc[0],
                      "quote": rules._one_line(doc[1], 200)}
            source_text = doc[1]
        elif url:
            source = {"source_kind": "web", "source_url": url}
        key = trigger.key if trigger.token in ("pedido", "varredura") else f"{partner.kind}:{trigger.key}"
        comment = AdvisorComment(
            id=new_id(), session_id=session_id, at_ms=inp.now_ms, kind=partner.kind,
            text=partner.text[:rules.TEXT_MAX], dedupe_key=key, origin=origin, created_at=self._wall(),
            seek_ms=trigger.segment.start_ms if trigger.segment is not None else None, worded=True, **source,
        )
        return await self._insert(comment, source_text)

    # ------------------------------------------------------------------ gravar e publicar

    async def _insert(self, comment: AdvisorComment, source_text: str | None) -> AdvisorComment | None:
        """Grava pelo insert guardado e relê pela leitura que junta a origem. None quando nada foi gravado (chave
        usada, fonte mudou ou saiu) ou quando a origem foi para a lixeira entre o insert e a leitura."""
        if not await self._store.add_advisor_comment(comment, source_text=source_text):
            return None
        log.info("advisor comment session=%s kind=%s origin=%s", comment.session_id, comment.kind, comment.origin)
        rows = await self._store.list_advisor_comments(comment.session_id)
        return next((row for row in rows if row.id == comment.id), None)

    async def _store_comment(
        self, session_id: str, candidate: rules.Candidate, *, at_ms: int, origin: str
    ) -> AdvisorComment | None:
        """Aviso fixo (tarefa, tempo, tempo de fala): texto do modelo de frase, sem modelo de linguagem."""
        comment = AdvisorComment(
            id=new_id(), session_id=session_id, at_ms=at_ms, kind=candidate.kind,
            text=rules.render(candidate, self._ui_language()), dedupe_key=candidate.key, origin=origin,
            created_at=self._wall(), seek_ms=candidate.seek_ms,
        )
        return await self._insert(comment, candidate.source)

    async def tick(self) -> AdvisorComment | None:
        comment = await self._tick()
        await self.publish_status()  # evento só quando o status mudou
        return comment

    async def _tick(self) -> AdvisorComment | None:
        session_id = self._live_session()
        mode = await advisor_mode(self._store)
        if mode not in ("auto", "quiet") or await self.available() != "ok":
            return None
        if session_id is None or not await self._enter(session_id):
            return None
        if self._capture.asr_busy() or self._lock.locked():
            return None
        async with self._lock:
            await self._read_feedback()
            kinds = await advisor_kinds(self._store)
            inp = await self._input(session_id, asked=False)
            history = await self._store.list_advisor_history(session_id)
            chosen = rules.pick(rules.candidates(inp), history, kinds=kinds, now_ms=inp.now_ms,
                                pace=self._learned.pace)
            comment = None
            if chosen is None or chosen.kind != "time":
                comment = await self._partner_tick(session_id, inp, kinds, history)
            if comment is None and chosen is not None:
                comment = await self._store_comment(session_id, chosen, at_ms=inp.now_ms, origin="rule")
            if comment is not None:
                await self._publish(comment, silent=mode == "quiet")
            return comment

    async def _partner_tick(self, session_id: str, inp: rules.RuleInput, kinds, history) -> AdvisorComment | None:
        """O primeiro gatilho com vaga no ritmo vira uma consulta; no máximo uma por tique. Gatilho sem vaga espera o
        próximo tique enquanto está na janela dele; a varredura sem vaga é descartada."""
        if not any(k in kinds and k not in self._aside for k in rules.PARTNER_KINDS):
            return None
        for trigger in await self._triggers(inp):
            paced = self._paced(trigger, inp, history, kinds)
            if paced:
                return await self._partner(session_id, inp, trigger, paced, history, origin="rule")
            if trigger.token == "varredura":
                self._sweep_done(inp)
        return None

    async def check_now(self) -> list[AdvisorComment]:
        """Pedido da pessoa ("Ponto de apoio"): no máximo um comentário do parceiro, sem ritmo e dentro dos tetos, e
        os avisos de tarefa e tempo."""
        out = await self._check_now()
        await self.publish_status()
        return out

    async def _check_now(self) -> list[AdvisorComment]:
        if await self.available() != "ok":
            return []
        session_id = self._live_session()
        if session_id is None or not await self._enter(session_id):
            return []
        try:
            await asyncio.wait_for(self._lock.acquire(), CHECK_NOW_WAIT_S)
        except TimeoutError:
            self._note("partner", "skipped:busy", self._last["at_ms"] if self._last else 0)
            return []
        try:
            await self._read_feedback()
            kinds = await advisor_kinds(self._store)
            inp = await self._input(session_id, asked=True)
            history = await self._store.list_advisor_history(session_id)
            out = []
            partner_kinds = frozenset(k for k in rules.PARTNER_KINDS if k in kinds and k not in self._aside)
            if partner_kinds:
                n = 1 + sum(c.dedupe_key.startswith("asked:") for c in history)
                trigger = rules.Trigger("pedido", None, f"asked:{n}")
                comment = await self._partner(session_id, inp, trigger, partner_kinds, history, origin="asked")
                if comment is not None:
                    await self._publish(comment, silent=True)
                    out.append(comment)
            rule_kinds = [kind for kind in kinds if kind in ("task", "time")]
            for candidate in rules.pick_asked(rules.candidates(inp), history, kinds=rule_kinds):
                comment = await self._store_comment(session_id, candidate, at_ms=inp.now_ms, origin="asked")
                if comment is not None:
                    await self._publish(comment, silent=True)
                    out.append(comment)
            return out
        finally:
            self._lock.release()

    async def _publish(self, comment: AdvisorComment, *, silent: bool) -> None:
        await self._bus.publish(
            {"type": "advisor", "session_id": comment.session_id, "silent": silent, "comment": comment_out(comment)}
        )
