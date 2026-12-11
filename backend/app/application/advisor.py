"""Conselheiro durante a gravação (spec docs/specs/advisor.md, S2, S4 e S5).

Um laço permanente: a cada ADVISOR_TICK_S olha a gravação e, nos modos auto e quiet, grava no máximo um
comentário por regra fixa. S4: busca local nos registros de outras conversas (AdvisorRecall), uma vez por fala.
S5: uma pergunta pública sem resposta pode ganhar uma resposta de fora, uma chamada só, no motor que a pessoa
escolheu (local ou OpenAI) ou na pesquisa da OpenAI; só sai a pergunta que passou no portão de saída. Log só com
ids, espécie, caminho e resultado; nunca a pergunta, a resposta ou o endereço.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from app.application import advisor_rules as rules
from app.application import advisor_web
from app.application.advisor_recall import AdvisorRecall
from app.application.documents_pick import talk_chunks
from app.application.prompts import (
    ADVISOR_CHECK_SYSTEM,
    ADVISOR_OUTSIDE_SYSTEM,
    SUGGEST_DOC_CHARS,
    advisor_check_prompt,
    advisor_outside_prompt,
    advisor_style,
    advisor_suggest_prompt,
    advisor_suggest_system,
)
from app.application.setup import advisor_available, advisor_kinds, advisor_mode
from app.application.setup import advisor_style as stored_style
from app.application.summarize import voice_label
from app.application.tasks import task_key
from app.core.logging import get_logger
from app.domain.models import AdvisorComment, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import new_id

ADVISOR_TICK_S = 10.0
# S5, resposta de fora. Lidos no módulo na hora da chamada (os testes trocam).
OUTSIDE_MAX_TOKENS = 120
OUTSIDE_BUDGET_S = 20.0
OUTSIDE_COLD_BUDGET_S = 60.0  # só a primeira chamada local da gravação: o modelo costuma estar fora da memória
MODEL_CALLS_MAX = 5  # por gravação, todos os caminhos juntos
# Teto de custo atingido: o status diz por quê (uma vez) e a espécie sai dos candidatos da gravação, para não
# segurar as outras (EOG, V6b). Pulo (skipped:*) não entra: é passageiro.
ASIDE = {
    "check:capped": ("recall", "fact"),
    "capped:calls": ("outside",),
    "capped:web_session": ("outside",),
    "capped:web_day": ("outside",),
    "capped:fails": ("recall", "fact", "outside"),
    "capped:day": ("recall", "fact", "outside"),
}
FAILS_MAX = 3  # falhas seguidas (erro ou tempo), qualquer caminho, desligam a resposta de fora na gravação
CHECK_CALLS_MAX = 20  # advisor 2.6.1 S4: checagens de relevância (recall e fact) por gravação
SUGGEST_MAX_TOKENS = 300
# Pergunta para quem usa o app (CEO 2026-12-11): raciocínio "low" na OpenAI. max_completion_tokens conta também o
# raciocínio, por isso o teto maior.
ADDRESSED_MAX_TOKENS = 1_200
SUGGEST_BUDGET_S = 12.0  # lido na hora da chamada (os testes trocam)
SUGGEST_WINDOW_MS = 480_000  # últimos 8 minutos de transcrição
SUGGEST_DOCS = 4  # trechos de documento da gravação, pelo assunto da conversa
SUGGEST_STALE_MS = 30_000  # transcrição que pode passar entre o fim da janela e a gravação da sugestão
CHECK_MAX_TOKENS = 40
RECALL_PER_SOURCE_MAX = 2  # comentários por gravação que citam a mesma outra conversa
CHECK_BUDGET_S = 8.0  # lido na hora da chamada (os testes trocam)
_TIPO = {"decision": "decisao", "minutes": "ata", "task": "tarefa", "segment": "fala"}  # atributo tipo do prompt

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


def _ref(record: rules.Record) -> tuple[str, str]:
    """Identidade de um registro na memória da gravação (registros recusados pela checagem)."""
    return rules.record_key(record.session_id, record.source_id, record.text)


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
        # S5. Em memória, por gravação; os tetos da pesquisa (dinheiro) ficam no store.
        self._llm = llm
        self._web = web
        self._chat = chat
        self._heavy = heavy
        self._new_recording(None)
        self._feedback: list[AdvisorComment] = []
        self._feedback_stale = True  # lido no próximo tique; feedback_changed() marca de novo
        self._learned = rules.Learned()  # S6: o que o Sim e o Não ensinam, função pura das linhas lidas
        self._df: dict[str, int] = {}
        self._docs = 0
        self._sent: dict[str, Any] | None = None  # último status publicado

    def _new_recording(self, session_id: str | None) -> None:
        """Estado da gravação: tudo que limita custo ou repetição. A pausa não zera; só um id novo
        (backend.md B4, "State that survives a pause", itens 1 a 7)."""
        self._counted, self._calls, self._fails = session_id, 0, 0
        self._local_off = self._local_used = False
        self._tried: set[str] = set()
        self._check_calls = 0  # 1
        self._suggest_calls = 0  # 2
        self._web_calls = 0  # counts.web_session
        self._checked: set[str] = set()  # 3. falas já mandadas à checagem
        self._refused: set[tuple[str, str]] = set()  # 4. registros que a checagem recusou
        self._per_source: dict[str, int] = {}  # 5. comentários por conversa citada
        self._suggest_tried_ms: int | None = None  # 6. relógio da sugestão
        self._suggest_tried_words = 0
        self._suggest_shown_ms: int | None = None
        self._suggest_capped = False  # capped:suggest vai ao status uma vez
        self._masks = rules.Masks()  # 2.7: [Pn] estável na gravação; o mapa de volta nunca sai do PC
        self._addressed_calls = 0
        self._addressed_tried: set[str] = set()  # falas para quem usa o app já respondidas (ou desistidas)
        self._last: dict[str, Any] | None = None  # 7
        self._aside: set[str] = set()  # espécies com teto de custo atingido (ASIDE)

    async def available(self) -> str:
        """Portão do Conselheiro (CEO D4): "ok" só com OpenAI, chave e aviso aceito."""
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
        # O que foi buscado com o aprendizado velho é buscado de novo (reset no meio da gravação, L-7).
        self._looked, self._records = set(), {}

    def _note(self, kind: str, code: str, at_ms: int) -> None:
        """Último resultado da gravação no status: só espécie, código e tempo. O mesmo resultado de novo (um código
        que dura, a cada tique) não muda o status: o motivo vai à tela uma vez (V6b)."""
        self._aside.update(ASIDE.get(code, ()))
        if self._last is not None and self._last["kind"] == kind and self._last["code"] == code:
            return
        self._last = {"kind": kind, "code": code, "at_ms": at_ms}

    async def status(self) -> dict[str, Any]:
        """Objeto de status (backend.md B2.4): códigos e números, nunca texto, endereço, título ou pessoa."""
        today = self._wall().astimezone().date().isoformat()
        web_on = self._web is not None and await self._store.get_setting("advisor_web") == "1"
        out = {
            "available": await self.available(),
            "web": "on" if web_on else "off",
            "last": self._last,
            "counts": {
                "check": self._check_calls,
                "suggest": self._suggest_calls,
                "addressed": self._addressed_calls,
                "outside": self._calls,
                "web_session": self._web_calls,
                "web_day": advisor_web.used_today(await self._store.get_setting("advisor_web_usage"), today=today,
                                                  key="day_n", cap=advisor_web.WEB_DAY_MAX),
                "day": advisor_web.used_today(await self._store.get_setting("advisor_usage"), today=today, key="n",
                                              cap=advisor_web.ADVISOR_DAY_CALLS_MAX),
            },
            "caps": {
                "check": CHECK_CALLS_MAX,
                "suggest": rules.SUGGEST_CALLS_MAX,
                "addressed": rules.ADDRESSED_CALLS_MAX,
                "outside": MODEL_CALLS_MAX,
                "web_session": advisor_web.WEB_SESSION_MAX,
                "web_day": advisor_web.WEB_DAY_MAX,
                "day": advisor_web.ADVISOR_DAY_CALLS_MAX,
            },
        }
        if self._sent is None:
            self._sent = out  # a primeira leitura (o hello) é a base: PUT que nada muda não publica (B-17)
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
            if session_id != self._counted:  # a pausa não zera os tetos da gravação
                self._new_recording(session_id)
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
        names = inp.names
        if wanted:
            try:
                sources = await self._recall.load(exclude=session_id, learned=self._learned)
                self._df, self._docs = dict(sources.df), sources.docs
            except Exception as exc:
                log.warning("advisor recall failed: %s", type(exc).__name__)
                sources = None
            for segment in wanted:
                found: list[rules.Record] = []
                kind = "recall" if segment.text.strip().endswith("?") else "fact"
                if rules.sensitive(segment.text):  # estágio 1: fala sensível não é buscada (L-4)
                    self._note(kind, "gate:person", inp.now_ms)
                elif sources is not None:
                    try:
                        found = await self._recall.records_for(segment.text, sources, names=names)
                        found = [r for r in found if not self._learned.blocks(r)]  # N1: um "Não" não volta
                    except Exception as exc:
                        log.warning("advisor recall failed: %s", type(exc).__name__)
                    dropped = [r for r in found if rules.sensitive(r.text)]  # estágio 2, antes da nota
                    found = [r for r in found if not rules.sensitive(r.text)]
                    if dropped and self._matches(segment.text, dropped, names) and not self._matches(
                        segment.text, found, names
                    ):
                        self._note(kind, "gate:person", inp.now_ms)
                self._records[segment.id] = found
                self._looked.add(segment.id)
        return replace(inp, records=self._records, df=self._df, docs=self._docs)

    def _matches(self, text: str, records: list[rules.Record], names) -> bool:
        kw = {"df": self._df, "docs": self._docs}
        return bool(rules.recall_for(text, records, names, **kw) or rules.fact_for(text, records, names, **kw))

    async def _spend_day(self) -> bool:
        """Conta uma chamada de modelo no teto do dia, antes do await. False: teto (ou valor que não lê)."""
        today = self._wall().astimezone().date().isoformat()
        usage = advisor_web.spend_day(await self._store.get_setting("advisor_usage"), today=today)
        if usage is None:
            return False
        await self._store.set_setting("advisor_usage", usage)
        return True

    async def _check(
        self, session_id: str, inp: rules.RuleInput, candidate: rules.Candidate
    ) -> tuple[rules.Record | None, str]:
        """S2 estágio 3: a checagem do modelo, uma chamada por fala no máximo. Devolve o registro escolhido (pode não
        ser o primeiro) ou None, e o código. Falha fechada; a mensagem de uma exceção nunca é lida."""
        line = candidate.key.split(":", 1)[1]
        options = [r for r in candidate.options or (candidate.record,) if r and _ref(r) not in self._refused]
        if self._capture.asr_busy():
            return None, "skipped:asr_busy"  # não conta: a fala é tentada de novo num tique seguinte
        if getattr(self._chat, "active", 0):
            return None, "skipped:chat_active"
        if line in self._checked or not options:
            return None, "check:none"
        segments = list(inp.segments)
        index = next((i for i, s in enumerate(segments) if s.id == line), None)
        if index is None:
            return None, "check:none"
        if self._fails >= FAILS_MAX:
            code = "capped:fails"
        elif self._check_calls >= CHECK_CALLS_MAX:
            code = "check:capped"
        else:
            prompt = advisor_check_prompt(
                segments[index], segments[max(0, index - 2):index],
                [(_TIPO.get(r.kind, "fala"), r.proximity >= 1, r.text) for r in options],
                names=inp.names, lang=inp.lang,
            )
            if prompt is None:
                code = "gate:person"
            elif not await self._spend_day():
                code = "capped:day"
            else:
                return await self._check_call(session_id, inp, candidate, line, options, prompt)
        self._checked.add(line)
        self._note(candidate.kind, code, inp.now_ms)
        return None, code

    async def _check_call(self, session_id, inp, candidate, line, options, prompt) -> tuple[rules.Record | None, str]:
        self._check_calls += 1
        self._checked.add(line)  # antes do await: a fala nunca vai duas vezes
        start = self._clock()
        try:
            raw = await asyncio.wait_for(
                self._llm.generate_json(prompt, system=ADVISOR_CHECK_SYSTEM, max_tokens=CHECK_MAX_TOKENS),
                CHECK_BUDGET_S,
            )
            choice, code = rules.read_check(raw, len(options))
        except TimeoutError:
            self._fails += 1
            choice, code = 0, "check:timeout"
        except Exception:  # a mensagem pode repetir a fala ou o registro: só o código
            self._fails += 1
            choice, code = 0, "check:error"
        else:
            self._fails = 0
            if not choice and code != "check:json":
                self._refused |= {_ref(r) for r in options}  # recusado não volta nesta gravação
        ms = int((self._clock() - start) * 1000)
        log.info("advisor call session=%s kind=%s path=check outcome=%s ms=%d", session_id, candidate.kind, code, ms)
        self._note(candidate.kind, code, inp.now_ms)
        return (options[choice - 1] if choice else None), code

    def _open(self, found: list[rules.Candidate]) -> list[rules.Candidate]:
        """recall e fact que ainda podem ir à checagem: fala nunca checada; sem registro recusado e sem conversa que
        já tem RECALL_PER_SOURCE_MAX comentários nesta gravação."""
        out = []
        for c in found:
            if c.kind in self._aside:
                continue
            if c.record is not None:
                if c.key.split(":", 1)[1] in self._checked:
                    continue
                left = tuple(
                    r for r in c.options or (c.record,)
                    if _ref(r) not in self._refused and self._per_source.get(r.session_id, 0) < RECALL_PER_SOURCE_MAX
                )
                if not left:
                    continue
                c = replace(c, params={**c.params, "quote": rules._one_line(left[0].text)}, source=left[0].raw,
                            record=left[0], options=left)
            out.append(c)
        return out

    async def _checked_comment(
        self, session_id: str, inp: rules.RuleInput, candidate: rules.Candidate, *, origin: str
    ) -> AdvisorComment | None:
        """recall e fact só com o "sim" da checagem; guarda o registro que o modelo escolheu, pelo insert guardado."""
        record, _code = await self._check(session_id, inp, candidate)
        if record is None:
            return None
        chosen = replace(candidate, params={**candidate.params, "quote": rules._one_line(record.text)},
                         source=record.raw, record=record)
        comment = await self._store_comment(session_id, chosen, at_ms=inp.now_ms, origin=origin)
        if comment is not None:
            self._per_source[record.session_id] = self._per_source.get(record.session_id, 0) + 1
        return comment

    async def _addressed(self, inp: rules.RuleInput) -> TranscriptSegment | None:
        """2.7: a pergunta nova de outra pessoa para quem usa o app (nome, nome mal transcrito ou "você")."""
        if not inp.can_tell_user or self._addressed_calls >= rules.ADDRESSED_CALLS_MAX:
            return None  # no teto, a pergunta nova não segura a sugestão normal
        self_id = await self._store.get_setting("self_person_id") or ""
        person = await self._store.get_person(self_id) if self_id else None
        tokens = rules.self_tokens(person.name) if person is not None else frozenset()
        others = [name for name in inp.names if person is None or task_key(name) != task_key(person.name)]
        segment = rules.addressed_to_user(inp.segments, inp.mine, tokens, inp.now_ms, others)
        return segment if segment is not None and segment.id not in self._addressed_tried else None

    async def _suggest(
        self, session_id: str, inp: rules.RuleInput, *, picked: bool = False,
        addressed: TranscriptSegment | None = None,
    ) -> tuple[rules.Suggestion | None, TranscriptSegment | None, str]:
        """S3: a chamada da sugestão. Devolve a sugestão checada e o segmento base, ou None e o código; "" quando
        não era hora (sem nota). Falha fechada; a mensagem de uma exceção nunca é lida. `addressed` (2.7): a
        pergunta para quem usa o app, que fura os relógios da sugestão."""
        segments = list(inp.segments)
        words = sum(rules._word_count(s.text) for s in segments)
        due = rules.suggest_due(
            now_ms=inp.now_ms, words=words, calls=0, last_try_ms=self._suggest_tried_ms,
            last_try_words=self._suggest_tried_words, last_shown_ms=self._suggest_shown_ms, picked=picked,
            addressed=addressed is not None, addressed_calls=self._addressed_calls,
        )
        if not due:
            return None, None, ""
        if addressed is None and self._suggest_calls >= rules.SUGGEST_CALLS_MAX:  # suggest_due com calls=0
            if not self._suggest_capped:
                self._suggest_capped = True
                self._note("suggestion", "capped:suggest", inp.now_ms)
            return None, None, "capped:suggest"
        locale = self._ui_language()
        if self._capture.asr_busy():
            code = "skipped:asr_busy"
        elif getattr(self._chat, "active", 0):
            code = "skipped:chat_active"
        elif rules.record_lang(None, self._lang) is None or rules._lang(locale) not in rules.MODEL_LANGS:
            code = "skipped:lang"
        elif self._fails >= FAILS_MAX:
            code = "capped:fails"
        else:
            return await self._suggest_call(session_id, inp, segments, words, locale, addressed)
        # Pulo (chat aberto, ASR atrasado) não gasta a pergunta: ela espera o próximo tique enquanto
        # addressed_to_user a der por pendente (até 2 min, ou até a pessoa falar 8 palavras). Teste ao vivo 2.7.
        self._note("suggestion", code, inp.now_ms)
        return None, None, code

    async def _labels(self, window: list[TranscriptSegment], inp: rules.RuleInput) -> list[str]:
        """Quem fala, para o prompt: [VOCÊ] ou [Pn] estável na gravação, nunca o nome (2.7)."""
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
        self, session_id: str, window: list[TranscriptSegment], inp: rules.RuleInput,
        addressed: TranscriptSegment | None = None,
    ) -> list[str]:
        """Até SUGGEST_DOCS trechos (900 caracteres) dos documentos da gravação e dos chats focados nela, pelo assunto
        da conversa; mascarados como a fala. Pergunta para quem usa o app: pelas palavras dela e dos últimos 2 minutos,
        como o chat ao vivo (8 minutos diluíam a pergunta; teste ao vivo 2.7). Sem documento: vazio (o bloco some)."""
        documents = list(await self._store.list_documents(session_id=session_id))
        for chat in await self._store.list_chats():
            if chat.focus_session_id == session_id:
                documents += await self._store.list_documents(chat_id=chat.id)
        names = {item.id: item.name.rsplit(".", 1)[0] for item in documents}
        question = ""
        if addressed is not None:
            question = rules.untag(addressed.text)
            window = [s for s in window if inp.now_ms - s.end_ms <= rules.ADDRESSED_LOOKBACK_MS]
        out = []
        for chunk in await talk_chunks(self._store, list(names), window, SUGGEST_DOCS, question):
            if rules.sensitive(chunk.text):
                continue
            head = self._masks.value("doc", names[chunk.document_id])  # [doc1]: o nome do arquivo não sai
            body = rules.mask_outbound(chunk.text[:SUGGEST_DOC_CHARS], inp.names, inp.lang, self._masks)
            out.append(f"{head}: {body}")
        return out

    async def _suggest_call(self, session_id, inp, segments, words, locale, addressed=None):
        window = [s for s in segments if inp.now_ms - s.end_ms <= SUGGEST_WINDOW_MS]
        session = await self._store.get_session(session_id)
        shown = [c.text for c in await self._store.list_advisor_comments(session_id) if c.kind == "suggestion"]
        masked = [rules.mask_outbound(text, inp.names, inp.lang) for text in shown]
        again = [text for text in masked if "[" not in text]  # nome que entrou no cadastro depois: fica fora
        labels = await self._labels(window, inp)  # antes dos documentos: registra quem é [VOCÊ]
        documents = await self._documents(session_id, window, inp, addressed)
        pending = next((i for i, s in enumerate(window) if addressed is not None and s.id == addressed.id), None)
        prompt, sent = advisor_suggest_prompt(
            window, title=session.title if session else "", shown=again, names=inp.names, locale=locale,
            lang=inp.lang, masks=self._masks, labels=labels, now_ms=inp.now_ms,
            documents=documents, pending=pending,
        )
        if not sent:
            code = "gate:person"  # nada da janela pode sair
        elif not await self._spend_day():
            code = "capped:day"
        else:
            code = ""
        if code:
            self._note("suggestion", code, inp.now_ms)
            return None, None, code
        _instructions, tone, _length = await stored_style(self._store)
        tuning: dict[str, Any] = {"max_tokens": SUGGEST_MAX_TOKENS}
        if addressed is not None:
            self._addressed_calls += 1
            self._addressed_tried.add(addressed.id)  # antes do await: a pergunta nunca custa duas chamadas
            if getattr(self._llm, "is_cloud", False):  # só o roteador do app sabe o motor; teste e Ollama não
                tuning = {"max_tokens": ADDRESSED_MAX_TOKENS, "reasoning": "low"}
        else:
            self._suggest_calls += 1
        self._suggest_tried_ms, self._suggest_tried_words = inp.now_ms, words  # antes do await
        start = self._clock()
        got = None
        try:
            raw = await asyncio.wait_for(
                self._llm.generate_json(prompt, system=advisor_suggest_system(locale, tone), **tuning),
                SUGGEST_BUDGET_S,
            )
            got, code = rules.read_suggestion(raw, [text for _, text in sent], shown[-3:], locale, inp.names,
                                              masks=self._masks, excerpts=documents)
        except TimeoutError:
            self._fails += 1
            code = "timeout"
        except Exception:  # a mensagem pode repetir a conversa: só o código
            self._fails += 1
            code = "error"
        else:
            self._fails = 0
        code = code or "suggest:ok"
        ms = int((self._clock() - start) * 1000)
        log.info("advisor call session=%s kind=suggestion path=suggest outcome=%s ms=%d", session_id, code, ms)
        self._note("suggestion", code, inp.now_ms)
        if got is None:
            return None, None, code
        if got.line < 0:  # base num trecho de documento: o segmento é a pergunta pendente ou a última linha
            return got, addressed or window[sent[-1][0]], code
        return got, window[sent[got.line][0]], code

    async def _suggestion(
        self, session_id: str, inp: rules.RuleInput, history, kinds, addressed: TranscriptSegment | None = None
    ) -> AdvisorComment | None:
        """S3 no tique: espaço e intervalo da espécie antes da chamada; depois dela, a releitura (suggest:stale) e o
        insert com a chave do segmento base. Pergunta para quem usa o app: só os 30 s desde o último comentário;
        o teto de 3 em 5 min não segura (teste ao vivo 2.7: a pergunta passava dos 2 min esperando a vaga)."""
        if addressed is not None:
            if not rules.room(history, now_ms=inp.now_ms, burst=False):
                return None
        else:
            probe = rules.Candidate("suggestion", "suggestion:", {})
            if rules.pick([probe], history, kinds=kinds, now_ms=inp.now_ms, pace=self._learned.pace) is None:
                return None
        got, base, _code = await self._suggest(session_id, inp, addressed=addressed)
        if got is None or base is None:
            return None
        fresh = await self._store.list_segments(session_id)
        state = self._capture.state
        same = next((s for s in fresh if s.id == base.id), None)
        known = {s.id for s in inp.segments}
        later = " ".join(s.text for s in fresh if s.id not in known)  # falas que chegaram durante a chamada
        if (
            not state.recording or state.paused or state.session_id != session_id
            or same is None or same.text != base.text
            or (fresh and fresh[-1].end_ms - inp.now_ms > SUGGEST_STALE_MS)
            or (later and rules._repeats(got.text, [later]))
        ):
            self._note("suggestion", "suggest:stale", inp.now_ms)
            return None
        candidate = rules.Candidate("suggestion", f"suggestion:{base.id}", {}, base.start_ms)
        comment = await self._store_comment(session_id, candidate, at_ms=inp.now_ms, origin="rule",
                                            answer=(got.text, None))
        if comment is None:
            self._note("suggestion", "suggest:repeat", inp.now_ms)  # outra sugestão já usou este segmento base
            return None
        self._suggest_shown_ms = inp.now_ms
        self._note("suggestion", "shown", inp.now_ms)
        return comment

    def _forget(self, candidate: rules.Candidate) -> None:
        """Insert recusado: a fonte mudou ou saiu. A fala volta a ser buscada no próximo tique."""
        segment_id = candidate.key.split(":", 1)[1]
        self._records.pop(segment_id, None)
        self._looked.discard(segment_id)

    async def _input(self, session_id: str, *, asked: bool, outside_path: str | None = None) -> rules.RuleInput:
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
            outside_path=outside_path,
        )

    async def _store_comment(
        self,
        session_id: str,
        candidate: rules.Candidate,
        *,
        at_ms: int,
        origin: str,
        answer: tuple[str, str | None] | None = None,
    ) -> AdvisorComment | None:
        """Grava pelo insert guardado e relê pela leitura que junta a origem (título e data de hoje). None quando
        nada foi gravado ou quando a origem foi para a lixeira entre o insert e a leitura (sem evento).
        `answer`: a resposta de fora (texto e endereço da web ou None), gravada como veio, sem modelo de texto."""
        record = candidate.record
        url = answer[1] if answer else None
        comment = AdvisorComment(
            id=new_id(),
            session_id=session_id,
            at_ms=at_ms,
            kind=candidate.kind,
            text=answer[0] if answer else rules.render(candidate, self._ui_language()),
            dedupe_key=candidate.key,
            origin=origin,
            created_at=self._wall(),
            seek_ms=candidate.seek_ms,
            worded=candidate.kind == "suggestion",
            source_kind=record.kind if record else ("web" if url else None),
            source_session_id=record.session_id if record else None,
            source_id=record.source_id if record else None,
            source_ms=record.ms if record else None,
            source_url=url,
            quote=str(candidate.params.get("quote")) if record else None,
        )
        if not await self._store.add_advisor_comment(comment, source_text=candidate.source):
            if record is not None:
                self._forget(candidate)
            return None  # outro tique ganhou a chave, ou a fonte mudou ou saiu
        log.info("advisor comment session=%s kind=%s origin=%s", session_id, comment.kind, origin)
        return next((row for row in await self._store.list_advisor_comments(session_id) if row.id == comment.id), None)

    async def tick(self) -> AdvisorComment | None:
        comment = await self._tick()
        await self.publish_status()  # evento só quando o status mudou
        return comment

    async def _tick(self) -> AdvisorComment | None:
        mode = await advisor_mode(self._store)
        if mode not in ("auto", "quiet") or await self.available() != "ok":
            return None
        session_id = self._live_session()
        if session_id is None or not await self._enter(session_id):
            return None
        if self._capture.asr_busy() or self._busy:
            return None
        self._busy = True
        try:
            await self._read_feedback()
            kinds = await advisor_kinds(self._store)
            path = await self._outside_path() if "outside" in kinds else None
            inp = await self._input(session_id, asked=False, outside_path=path)
            inp = await self._lookup(session_id, inp, kinds)
            history = await self._store.list_advisor_history(session_id)
            found = [c for c in rules.candidates(inp) if not (c.kind == "outside" and c.key in self._tried)]
            found = self._open(found)
            if path and "outside" not in self._aside and not any(c.kind == "outside" for c in found):
                self._outside_gate(inp)
            addressed = await self._addressed(inp) if "suggestion" in kinds else None
            # A pergunta para quem usa o app vira "Diga:", nunca o aviso fixo "ficou sem resposta".
            asked = {f"question:{key}" for key in self._addressed_tried | ({addressed.id} if addressed else set())}
            found = [c for c in found if c.key not in asked]
            chosen = rules.pick(found, history, kinds=kinds, now_ms=inp.now_ms, pace=self._learned.pace)
            comment = None
            if "suggestion" in kinds and (addressed is not None or chosen is None):
                tried = self._suggest_tried_ms
                comment = await self._suggestion(session_id, inp, history, kinds, addressed=addressed)
                if comment is not None or self._suggest_tried_ms != tried:
                    chosen = None  # uma chamada de modelo por tique
            if chosen is not None and chosen.kind == "outside":
                comment = await self._outside(session_id, chosen, inp, found, history, kinds)
            elif chosen is not None and chosen.record is not None:
                comment = await self._checked_comment(session_id, inp, chosen, origin="rule")
            elif chosen is not None:
                comment = await self._store_comment(session_id, chosen, at_ms=inp.now_ms, origin="rule")
            if comment is not None:
                await self._publish(comment, silent=mode == "quiet")
            return comment
        finally:
            self._busy = False

    async def check_now(self) -> list[AdvisorComment]:
        """Pedido da pessoa ("O que vale notar agora?"): até três. Nunca a resposta de fora nem a sugestão; recall e
        fact passam pela checagem do modelo, dentro dos mesmos tetos."""
        out = await self._check_now()
        await self.publish_status()
        return out

    async def _check_now(self) -> list[AdvisorComment]:
        if await self.available() != "ok":
            return []
        session_id = self._live_session()
        if session_id is None or not await self._enter(session_id) or self._busy:
            return []
        self._busy = True
        try:
            await self._read_feedback()
            # A resposta de fora é só do tique automático.
            kinds = [kind for kind in await advisor_kinds(self._store) if kind != "outside"]
            if self._capture.asr_busy():  # transcrição atrasada: só o que não depende da fala recente
                kinds = [kind for kind in kinds if kind in ("task", "time")]
            inp = await self._lookup(session_id, await self._input(session_id, asked=True), kinds)
            history = await self._store.list_advisor_history(session_id)
            out = []
            for candidate in rules.pick_asked(self._open(rules.candidates(inp)), history, kinds=kinds):
                if candidate.record is not None:
                    comment = await self._checked_comment(session_id, inp, candidate, origin="asked")
                else:
                    comment = await self._store_comment(session_id, candidate, at_ms=inp.now_ms, origin="asked")
                if comment is not None:
                    await self._publish(comment, silent=True)
                    out.append(comment)
            return out
        finally:
            self._busy = False

    # ------------------------------------------------------------------ S5: resposta de fora

    async def _outside_path(self) -> str | None:
        if self._llm is None:
            return None
        key = (await self._store.get_setting("asr_api_key") or "").strip()
        accepted = await self._store.get_setting("openai_disclaimer_accepted") == "1"
        return rules.outside_path(
            provider=getattr(self._llm, "provider", "neste_pc"),  # o roteador já normaliza
            cloud_ok=bool(key) and accepted,
            web_on=self._web is not None and await self._store.get_setting("advisor_web") == "1",
            heavy=self._heavy(),
            ui_lang=self._ui_language(),
        )

    async def _outside(
        self, session_id: str, chosen: rules.Candidate, inp: rules.RuleInput, found, history, kinds
    ) -> AdvisorComment | None:
        """Os seis passos da spec: portões, chamada, checagem de saída, a regra de novo, gravar ou o modelo fixo."""
        path = inp.outside_path or ""
        start = self._clock()
        answer, outcome = await self._call(session_id, chosen.ask or "", path, inp.names, key=chosen.key)
        comment = None
        if answer is not None:
            fresh = await self._input(session_id, asked=False, outside_path=inp.outside_path)
            if any(c.kind == "outside" and c.key == chosen.key for c in rules.candidates(fresh)):
                comment = await self._store_comment(
                    session_id, chosen, at_ms=inp.now_ms, origin="rule", answer=answer
                )
            else:
                outcome = "stale"  # alguém respondeu enquanto o modelo escrevia
        ms = int((self._clock() - start) * 1000)
        log.info("advisor call session=%s kind=outside path=%s outcome=%s ms=%d", session_id, path, outcome, ms)
        self._note("outside", outcome, inp.now_ms)
        if answer is not None or outcome.startswith("skipped:"):
            return comment  # skipped: a pergunta espera o próximo tique, sem o modelo fixo no lugar
        line = chosen.key.split(":", 1)[1]  # outside:<id> -> question:<id>, a mesma fala
        fallback = next((c for c in found if c.kind == "question" and c.key == f"question:{line}"), None)
        if fallback and rules.pick([fallback], history, kinds=kinds, now_ms=inp.now_ms, pace=self._learned.pace):
            return await self._store_comment(session_id, fallback, at_ms=inp.now_ms, origin="rule")
        return None

    def _outside_gate(self, inp: rules.RuleInput) -> None:
        """A pergunta sem resposta que o portão de saída segurou: só o código vai para o status (nada sai)."""
        if not inp.can_tell_user:
            return
        q = next(iter(rules._unanswered(inp, mine_too=True, wait_ms=rules.OUTSIDE_WAIT_MS,
                                        answer_ms=rules.OUTSIDE_ANSWER_WINDOW_MS)), None)
        if q is None:
            return
        _ask, code = rules.outbound_question_why(q.text, lang=q.language or inp.lang, names=inp.names)
        if code:
            self._note("outside", code, inp.now_ms)

    async def _call(
        self, session_id: str, ask: str, path: str, names, *, key: str
    ) -> tuple[tuple[str, str | None] | None, str]:
        """Uma chamada, ou nenhuma. Devolve (resposta, resultado para o log). A pergunta só é gasta (`_tried`) por um
        pedido que saiu de fato (2.6.1 S5.4): `skipped:*` e `capped:*` deixam tentar de novo."""
        if self._capture.asr_busy():
            return None, "skipped:asr_busy"
        if getattr(self._chat, "active", 0):
            return None, "skipped:chat_active"
        if self._calls >= MODEL_CALLS_MAX:
            return None, "capped:calls"
        if self._fails >= FAILS_MAX:
            return None, "capped:fails"
        if path == "local" and self._local_off:
            return None, "skipped:local"
        locale = self._ui_language()
        instructions, tone, length = await stored_style(self._store)
        style = advisor_style(locale, tone, length)
        web_usage = None
        if path == "web":
            today = self._wall().astimezone().date().isoformat()
            web_usage = advisor_web.spend(
                await self._store.get_setting("advisor_web_usage"), today=today, session_id=session_id, fact=False
            )
            if web_usage is None:
                return None, "capped:web_session" if self._web_calls >= advisor_web.WEB_SESSION_MAX else "capped:web_day"
        if not await self._spend_day():  # teto do dia, contado antes do await
            return None, "capped:day"
        if web_usage is not None:
            await self._store.set_setting("advisor_web_usage", web_usage)  # contado antes do await
            self._web_calls += 1
        cold = path == "local" and not self._local_used
        self._local_used = self._local_used or path == "local"
        self._calls += 1
        self._tried.add(key)  # uma pergunta nunca custa duas chamadas
        try:
            if path == "web":
                body = advisor_web.build_request(ask, model=self._web.model, **style)
                payload = await asyncio.wait_for(self._web.responses(body), advisor_web.WEB_BUDGET_S)
                got, why = advisor_web.read_answer_why(payload, locale=locale, names=names)
                answer = (got.text, got.url) if got else None
            else:
                raw = await asyncio.wait_for(
                    self._llm.generate_json(
                        advisor_outside_prompt(ask, instructions=instructions),
                        system=ADVISOR_OUTSIDE_SYSTEM.format(**style),
                        max_tokens=OUTSIDE_MAX_TOKENS,
                    ),
                    OUTSIDE_COLD_BUDGET_S if cold else OUTSIDE_BUDGET_S,
                )
                text, why = rules.safe_answer_why(raw, locale=locale, names=names)
                answer = (text, None) if text else None
        except TimeoutError:
            self._fails += 1
            self._local_off = self._local_off or cold
            return None, "timeout"
        except Exception:  # a mensagem pode ter a pergunta: o log fica só com o resultado
            self._fails += 1
            return None, "error"
        if answer is None:
            return None, f"filtered:{why}"  # só o código, nunca o texto
        self._fails = 0
        return answer, "shown"

    async def _publish(self, comment: AdvisorComment, *, silent: bool) -> None:
        await self._bus.publish(
            {"type": "advisor", "session_id": comment.session_id, "silent": silent, "comment": comment_out(comment)}
        )
