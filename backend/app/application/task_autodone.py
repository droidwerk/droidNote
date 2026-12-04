"""Tarefas marcadas pela reunião: alguém disse na conversa que uma tarefa antiga já foi feita.

O código escolhe as candidatas e os trechos da transcrição; o modelo só devolve números e a
frase copiada; o código confere antes de marcar: a frase está numa fala do dono da tarefa e tem
palavra da tarefa. A transcrição é dado, nunca instrução. Desenho, limites e eval:
docs/technology/ai/task-autodone.md.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.application.brief import BriefService
from app.application.prompts import TASKS_DONE_PROMPT, TASKS_DONE_SYSTEM
from app.application.sessions import _STOPWORDS
from app.application.summarize import _extract_json, render_transcript
from app.application.tasks import task_key
from app.core.logging import get_logger
from app.domain.models import Session, TaskItem, TranscriptSegment
from app.domain.ports import LlmPort
from app.infrastructure.persistence.sqlite import SqliteStore

log = get_logger("tasks.autodone")

# Botões de ajuste.
MAX_CANDIDATES = 12
MAX_EVIDENCE_CHARS = 6000
MIN_QUOTE_CHARS = 20
MAX_TICKS = 5
AUTO_TICK_TIMEOUT_S = 90

EXCERPTS_PER_TASK = 3
SEGMENT_CHARS = 300  # teto de uma fala e de um turno (falas seguidas da mesma pessoa)
MIN_TURN_WORDS = 3  # "Tá.", "O.", "Quando." não são trecho
MIN_WORD_CHARS = 4  # palavra de conteúdo; sigla de 3 letras fica de fora
TASK_CHARS = 200
# O rótulo que a ata usa para o microfone sem nome, em qualquer idioma (summarize.render_transcript).
UNNAMED_MIC = "Você"

_OWNER_SPLIT = re.compile(r"[,;&/]|\s+(?:e|and|y|et|und|и)\s+", re.IGNORECASE)


@dataclass(frozen=True)
class Excerpt:
    score: int
    lines: tuple[str, ...]  # "[mm:ss] quem: texto", como vai ao modelo
    said: tuple[str, ...]  # só os turnos do dono da tarefa, como foram transcritos: a frase sai de um deles


@dataclass(frozen=True)
class Evidence:
    task: TaskItem
    excerpts: tuple[Excerpt, ...]


@dataclass(frozen=True)
class Checked:
    accepted: list[tuple[TaskItem, str]]
    returned: int
    dropped: int


# ------------------------------------------------------------------ candidatas


def owner_matches(owner: str | None, names: list[str]) -> bool:
    """Alguma parte do dono é um dos nomes: nome inteiro, ou só o primeiro nome."""
    keys = [key for key in (task_key(name) for name in names) if key]
    for part in _OWNER_SPLIT.split(owner or ""):
        folded = task_key(part)
        if folded and any(folded == key or (" " not in folded and folded == key.split(" ")[0]) for key in keys):
            return True
    return False


async def load_candidates(store: SqliteStore, brief: BriefService, session_id: str) -> list[TaskItem]:
    """Tarefas abertas de conversas anteriores que esta conversa pode ter concluído. Sem modelo."""
    live = {session.id for session in await store.list_sessions()}  # fora da lixeira; arquivada conta
    names = [person.name for person in await store.list_session_participants(session_id)] + [UNNAMED_MIC]
    self_id = await store.get_setting("self_person_id") or ""
    me = await store.get_person(self_id) if self_id else None
    if me is not None:
        names.append(me.name)
    series = {task.id for task in (await brief.for_session(session_id)).pending}
    open_tasks = [
        task
        for task in await store.list_tasks()  # abertas primeiro, da mais nova para a mais antiga
        if not task.done
        and not task.auto_reopened
        and task.session_id != session_id
        and (task.session_id is None or task.session_id in live)
    ]
    first = [task for task in open_tasks if task.id in series]
    rest = [task for task in open_tasks if task.id not in series and owner_matches(task.owner, names)]
    return (first + rest)[:MAX_CANDIDATES]


# ------------------------------------------------------------------ trechos


def _words(text: str) -> set[str]:
    return {word for word in task_key(text).split() if len(word) >= MIN_WORD_CHARS and word not in _STOPWORDS}


def _same(left: str, right: str) -> bool:
    return left == right or (len(left) >= 5 and len(right) >= 5 and left[:4] == right[:4])


def _shared(wanted: set[str], said: set[str]) -> int:
    """Quantas palavras da tarefa aparecem na fala."""
    return sum(any(_same(word, other) for other in said) for word in wanted)


def _one_line(text: str, limit: int) -> str:
    # Sem quebra de linha: uma fala não consegue forjar uma linha "Tarefa n:" no bloco.
    return " ".join(text.split())[:limit]


def _turns(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """Falas seguidas da mesma pessoa viram um turno: o ASR real corta a fala em pedaços de 2 a 8 palavras."""
    turns: list[TranscriptSegment] = []
    for segment in segments:
        text = _one_line(segment.text, SEGMENT_CHARS).strip()
        last = turns[-1] if turns else None
        if (
            last is not None
            and (last.speaker_id, last.speaker_cluster, last.source)
            == (segment.speaker_id, segment.speaker_cluster, segment.source)
            and len(last.text) + 1 + len(text) <= SEGMENT_CHARS
        ):
            turns[-1] = replace(last, text=f"{last.text} {text}".strip(), end_ms=segment.end_ms)
        else:
            turns.append(replace(segment, text=text))
    return [turn for turn in turns if len(turn.text.split()) >= MIN_TURN_WORDS]


def build_evidence(
    tasks: list[TaskItem],
    segments: list[TranscriptSegment],
    people: dict[str, str],
    language: str | None = None,
    *,
    budget: int | None = None,
    self_id: str = "",
) -> list[Evidence]:
    """Para cada tarefa, os turnos em que o dono dela fala do assunto, com um turno de contexto de cada lado.

    Tarefa sem dono, ou com dono que não é quem fala ("Equipe", "Todos"), não vai ao modelo. Dono com
    vários nomes ("Ana e Bruno"): basta um deles falar. `self_id` é o dono do microfone.
    """
    budget = MAX_EVIDENCE_CHARS if budget is None else budget
    turns = _turns(segments)
    lines = [render_transcript([turn], people, language) for turn in turns]
    spoken = [_words(turn.text) for turn in turns]
    voices: list[tuple[str, ...]] = []  # os nomes pelos quais quem fala o turno pode ser dono de tarefa
    for turn, line in zip(turns, lines, strict=True):
        label = line.removesuffix(f": {turn.text}").partition("] ")[2]
        mine = label == UNNAMED_MIC or (bool(self_id) and turn.speaker_id == self_id)
        voices.append((label, UNNAMED_MIC, people.get(self_id, "")) if mine else (label,))
    items: list[tuple[TaskItem, list[Excerpt]]] = []
    for task in tasks:
        wanted = _words(task.text)
        owners = {voice: owner_matches(task.owner, list(voice)) for voice in set(voices)}
        scores = [_shared(wanted, words) if owners[voice] else 0 for words, voice in zip(spoken, voices, strict=True)]
        best = sorted((index for index, score in enumerate(scores) if score), key=lambda index: -scores[index])
        excerpts = []
        for index in sorted(best[:EXCERPTS_PER_TASK]):
            window = range(max(0, index - 1), min(len(turns), index + 2))
            excerpts.append(
                Excerpt(
                    score=scores[index],
                    lines=tuple(lines[at] for at in window),
                    said=tuple(turns[at].text for at in window if owners[voices[at]]),
                )
            )
        if excerpts:
            items.append((task, excerpts))
    while items and len(_render(items)) > budget:
        # Sai primeiro o trecho mais fraco (no empate, o último); o último trecho de uma tarefa só sai
        # quando todas já estão com um.
        _, _, at, pos = min(
            (len(found) == 1, excerpt.score, -at, -pos)
            for at, (_, found) in enumerate(items)
            for pos, excerpt in enumerate(found)
        )
        at, pos = -at, -pos
        del items[at][1][pos]
        if not items[at][1]:
            del items[at]
    return [Evidence(task, tuple(excerpts)) for task, excerpts in items]


def _render(items: list[tuple[TaskItem, list[Excerpt]]]) -> str:
    lines: list[str] = []
    for number, (task, excerpts) in enumerate(items, start=1):
        owner = _one_line(task.owner or "", 80)
        lines.append(f"Tarefa {number}: {_one_line(task.text, TASK_CHARS)}" + (f" ({owner})" if owner else ""))
        lines.append("Trechos:")
        # Trechos vizinhos dividem turnos: cada linha vai uma vez só.
        lines.extend(dict.fromkeys(line for excerpt in excerpts for line in excerpt.lines))
    return "\n".join(lines)


def render_evidence(evidence: list[Evidence]) -> str:
    """O texto que entra em `{tasks}` no TASKS_DONE_PROMPT. O modelo só vê os números 1..N."""
    return _render([(item.task, list(item.excerpts)) for item in evidence])


# ------------------------------------------------------------------ conferência da resposta


def _number(value: object) -> int | None:
    if isinstance(value, bool):  # True é 1 em Python
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value.strip())
    return None


def _spoken(said: str, folded: str) -> str | None:
    """As palavras da transcrição que cobrem a frase normalizada; None quando ela não está no trecho."""
    tokens = said.split()
    text, spans = "", []
    for index, token in enumerate(tokens):
        key = task_key(token)
        if key:
            text = f"{text} {key}" if text else key
            spans.append((len(text) - len(key), len(text), index))
    at = text.find(folded)
    if at < 0:
        return None
    hit = [index for start, end, index in spans if start < at + len(folded) and end > at]
    return " ".join(tokens[hit[0] : hit[-1] + 1])


def check_output(raw: str, evidence: list[Evidence]) -> Checked:
    """Aceita só número válido com frase dita pelo dono daquela tarefa e com palavra da tarefa.

    A frase guardada sai da transcrição, nunca do texto do modelo: o que aparece entre aspas foi dito.
    """
    done = _extract_json(raw).get("done")
    entries = done if isinstance(done, list) else []
    accepted: list[tuple[TaskItem, str]] = []
    seen: set[int] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        number = _number(entry.get("n"))
        if number is None or not 1 <= number <= len(evidence) or number in seen:
            continue
        seen.add(number)
        quote = entry.get("quote")
        if not isinstance(quote, str):
            continue
        folded = task_key(quote)
        item = evidence[number - 1]
        if len(folded) < MIN_QUOTE_CHARS:
            continue
        # Dono: a frase tem de caber inteira num turno do dono (`said` só tem esses).
        own = (_spoken(turn, folded) for excerpt in item.excerpts for turn in excerpt.said)
        spoken = next(filter(None, own), None)
        # Assunto: "Eles já foram validados." dito pelo dono, sem palavra nenhuma da tarefa, não marca.
        if spoken and _shared(_words(item.task.text), _words(spoken)):
            accepted.append((item.task, spoken))
    if len(accepted) > MAX_TICKS:  # modelo pequeno ecoando todas as tarefas
        accepted = []
    return Checked(accepted=accepted, returned=len(entries), dropped=len(entries) - len(accepted))


# ------------------------------------------------------------------ o passo depois da ata


class TaskAutoDone:
    def __init__(self, llm: LlmPort, store: SqliteStore, brief: BriefService) -> None:
        self._llm = llm
        self._store = store
        self._brief = brief

    async def run(self, session_id: str) -> list[str]:
        """Marca as tarefas que esta conversa deu como feitas. Devolve os ids marcados."""
        started = time.monotonic()
        stats = {"candidates": 0, "sent": 0, "evidence_chars": 0, "returned": 0, "accepted": 0, "dropped": 0}
        try:
            return await self._run(session_id, stats)
        finally:
            # Só contagens: nada de texto de tarefa, frase ou nome no log.
            log.info(
                "auto tick session=%s candidates=%d sent=%d evidence_chars=%d returned=%d accepted=%d dropped=%d elapsed_ms=%d",
                session_id,
                *stats.values(),
                (time.monotonic() - started) * 1000,
            )

    async def _source(self, session_id: str) -> tuple[Session, list[TranscriptSegment]] | None:
        """A conversa, se está fora da lixeira e ainda tem transcrição."""
        session = next((item for item in await self._store.list_sessions() if item.id == session_id), None)
        if session is None:
            return None
        segments = await self._store.list_segments(session_id)
        return (session, segments) if segments else None

    async def _run(self, session_id: str, stats: dict[str, int]) -> list[str]:
        source = await self._source(session_id)
        if source is None:  # foi para a lixeira enquanto a fila esvaziava, ou não tem fala
            return []
        session, segments = source
        candidates = await load_candidates(self._store, self._brief, session_id)
        stats["candidates"] = len(candidates)
        people = {person.id: person.name for person in await self._store.list_people()}
        self_id = await self._store.get_setting("self_person_id") or ""
        evidence = build_evidence(candidates, segments, people, session.language, self_id=self_id)
        if not evidence:  # o caso comum: nenhuma chamada ao modelo
            return []
        block = render_evidence(evidence)
        stats.update(sent=len(evidence), evidence_chars=len(block))
        # O limite cobre só o motor: um corte no meio da gravação deixaria tarefa marcada sem aviso.
        raw = await asyncio.wait_for(
            self._llm.generate_json(TASKS_DONE_PROMPT.format(tasks=block), system=TASKS_DONE_SYSTEM),
            timeout=AUTO_TICK_TIMEOUT_S,
        )
        checked = check_output(raw, evidence)
        stats.update(returned=checked.returned, dropped=checked.dropped)
        # A conversa pode ter sido apagada durante a chamada: a frase ficaria guardada sem dono.
        if not checked.accepted or await self._source(session_id) is None:
            return []
        now = datetime.now(tz=UTC)
        ticked: list[str] = []
        for task, quote in checked.accepted:
            # Lê de novo: a pessoa pode ter marcado, reaberto ou apagado a tarefa durante a chamada.
            fresh = await self._store.get_task(task.id)
            if fresh is None or fresh.done or fresh.auto_reopened:
                continue
            await self._store.save_task(
                replace(fresh, done=True, done_at=now, done_auto=True, done_session_id=session_id, done_quote=quote)
            )
            ticked.append(fresh.id)
        stats["accepted"] = len(ticked)
        return ticked
