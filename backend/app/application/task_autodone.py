"""Tarefas marcadas pela reunião: alguém disse na conversa que uma tarefa antiga já foi feita.

O código escolhe as candidatas e os trechos da transcrição; o modelo só devolve números e a
frase copiada; o código confere a frase no trecho daquela tarefa antes de marcar. A transcrição
é dado, nunca instrução. Desenho, limites e eval: docs/technology/ai/task-autodone.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from app.application.brief import BriefService
from app.application.sessions import _STOPWORDS
from app.application.summarize import _extract_json, render_transcript
from app.application.tasks import task_key
from app.domain.models import TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore

# Botões de ajuste.
MAX_CANDIDATES = 12
MAX_EVIDENCE_CHARS = 6000
MIN_QUOTE_CHARS = 20
MAX_TICKS = 5
AUTO_TICK_TIMEOUT_S = 90

EXCERPTS_PER_TASK = 3
SEGMENT_CHARS = 300
TASK_CHARS = 200
# O rótulo que a ata usa para o microfone sem nome, em qualquer idioma (summarize.render_transcript).
UNNAMED_MIC = "Você"

_OWNER_SPLIT = re.compile(r"[,;&/]|\s+(?:e|and|y|et|und|и)\s+", re.IGNORECASE)


@dataclass(frozen=True)
class Excerpt:
    score: int
    lines: tuple[str, ...]  # "[mm:ss] quem: texto", como vai ao modelo
    text: str  # as falas sem prefixo, normalizadas, para conferir a frase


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
    return {word for word in task_key(text).split() if len(word) >= 3 and word not in _STOPWORDS}


def _same(left: str, right: str) -> bool:
    return left == right or (len(left) >= 5 and len(right) >= 5 and left[:4] == right[:4])


def _one_line(text: str, limit: int) -> str:
    # Sem quebra de linha: uma fala não consegue forjar uma linha "Tarefa n:" no bloco.
    return " ".join(text.split())[:limit]


def build_evidence(
    tasks: list[TaskItem],
    segments: list[TranscriptSegment],
    people: dict[str, str],
    language: str | None = None,
    *,
    budget: int | None = None,
) -> list[Evidence]:
    """Para cada tarefa, as falas desta conversa que dividem palavras com ela, dentro do orçamento."""
    budget = MAX_EVIDENCE_CHARS if budget is None else budget
    clipped = [replace(segment, text=_one_line(segment.text, SEGMENT_CHARS)) for segment in segments]
    spoken = [_words(segment.text) for segment in clipped]
    items: list[tuple[TaskItem, list[Excerpt]]] = []
    for task in tasks:
        wanted = _words(task.text)
        scores = [sum(any(_same(word, said) for said in words) for word in wanted) for words in spoken]
        best = sorted((index for index, score in enumerate(scores) if score), key=lambda index: -scores[index])
        # ponytail: trechos vizinhos podem repetir a mesma fala; fundir janelas se o orçamento apertar.
        excerpts = []
        for index in sorted(best[:EXCERPTS_PER_TASK]):
            window = clipped[max(0, index - 1) : index + 2]
            excerpts.append(
                Excerpt(
                    score=scores[index],
                    lines=tuple(render_transcript(window, people, language).splitlines()),
                    text=task_key(" ".join(segment.text for segment in window)),
                )
            )
        if excerpts:
            items.append((task, excerpts))
    while items and len(_render(items)) > budget:
        # Sai primeiro o trecho mais fraco (no empate, o último).
        _, at, pos = min((excerpt.score, -at, -pos) for at, (_, found) in enumerate(items) for pos, excerpt in enumerate(found))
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
        for excerpt in excerpts:
            lines.extend(excerpt.lines)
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


def check_output(raw: str, evidence: list[Evidence]) -> Checked:
    """Aceita só número válido com frase que está mesmo nos trechos daquela tarefa."""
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
        if len(folded) >= MIN_QUOTE_CHARS and any(folded in excerpt.text for excerpt in item.excerpts):
            accepted.append((item.task, " ".join(quote.split())))
    if len(accepted) > MAX_TICKS:  # modelo pequeno ecoando todas as tarefas
        accepted = []
    return Checked(accepted=accepted, returned=len(entries), dropped=len(entries) - len(accepted))
