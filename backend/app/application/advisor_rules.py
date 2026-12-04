"""Regras do Conselheiro (spec docs/specs/advisor.md, S2). Puro: sem I/O, sem modelo.

Um comentário só copia fala dita ou o texto de uma tarefa que já existe. Nenhum modelo nem nome de pessoa.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from app.application.task_autodone import _same, _words
from app.core.i18n import ui_message
from app.domain.models import ADVISOR_KINDS, AdvisorComment, TaskItem, TranscriptSegment

KINDS = ADVISOR_KINDS
PRIORITY = ("time", "question", "task", "talk_time")

TASK_AFTER_MS = 15 * 60_000
TIME_LEFT_MIN = 10
QUESTION_WAIT_MS = 40_000
QUESTION_LOOKBACK_MS = 180_000
QUESTION_MIN_WORDS = 5
ANSWER_MIN_WORDS = 3
TALK_MS = 4 * 60_000
TALK_FRESH_MS = 20_000
COOLDOWN_MS = 180_000
KIND_COOLDOWN_MS = {"time": 0, "question": 300_000, "task": 600_000, "talk_time": 900_000}
KIND_MAX = {"time": 1, "task": 2, "talk_time": 2}  # question: só o teto total
ASKED_MAX = 3
TEXT_MAX = 200
QUOTE_MAX = 140
TAG_WORDS = {"né", "certo", "tá", "ok", "sabe", "entendeu", "right", "verdad", "vero", "oder", "non", "да"}


@dataclass(frozen=True)
class RuleInput:
    segments: Sequence[TranscriptSegment]  # a sessão inteira, em ordem
    now_ms: int  # relógio da transcrição
    mine: Callable[[TranscriptSegment], bool]
    can_tell_user: bool  # False: só microfone e sem dono do microfone
    pending: Sequence[TaskItem]
    minutes_left: float | None
    asked: bool = False  # verificação pedida pela pessoa


@dataclass(frozen=True)
class Candidate:
    kind: str
    key: str  # chave única na sessão
    params: dict[str, str | int]  # só: quote, text, minutes, count
    seek_ms: int | None = None
    source: str | None = field(default=None, compare=False)  # texto cru da tarefa ou fala; só para o insert guardado


def _one_line(text: str, limit: int = QUOTE_MAX) -> str:
    return " ".join(text.split())[:limit]


def _word_count(text: str) -> int:
    return len(text.split())


def speaker_key(segment: TranscriptSegment) -> str | None:
    return segment.speaker_id or segment.speaker_cluster or segment.source


def _unmentioned(pending: Sequence[TaskItem], segments: Sequence[TranscriptSegment]) -> list[TaskItem]:
    said: set[str] = set()
    for segment in segments:
        said |= _words(segment.text)
    out = []
    for task in pending:
        wanted = _words(task.text)
        # Uma palavra em comum já conta como citada: o lado seguro é o silêncio.
        if wanted and not any(_same(word, other) for word in wanted for other in said):
            out.append(task)
    return out


def _question(inp: RuleInput) -> Candidate | None:
    segments = list(inp.segments)
    for index in range(len(segments) - 1, -1, -1):
        q = segments[index]
        if inp.now_ms - q.end_ms > QUESTION_LOOKBACK_MS:
            break
        text = q.text.strip()
        if inp.mine(q) or not text.endswith("?") or _word_count(text) < QUESTION_MIN_WORDS:
            continue
        last = re.sub(r"[^\w]", "", text.split()[-1].casefold())
        if last in TAG_WORDS or inp.now_ms - q.end_ms < QUESTION_WAIT_MS:
            continue
        asker = speaker_key(q)
        if any(
            speaker_key(later) != asker and _word_count(later.text) >= ANSWER_MIN_WORDS
            for later in segments[index + 1 :]
        ):
            continue
        return Candidate("question", f"question:{q.id}", {"quote": _one_line(text)}, q.start_ms, q.text)
    return None


def _talk(inp: RuleInput) -> Candidate | None:
    if not inp.can_tell_user:
        return None
    first = last = None
    for segment in reversed(inp.segments):
        if inp.mine(segment):
            last = last or segment
            first = segment
        elif _word_count(segment.text) >= ANSWER_MIN_WORDS:
            break
    if first is None or last is None:
        return None
    span = last.end_ms - first.start_ms
    if span < TALK_MS or inp.now_ms - last.end_ms > TALK_FRESH_MS:
        return None
    return Candidate("talk_time", f"talk:{first.id}", {"minutes": span // 60_000})


def candidates(inp: RuleInput) -> list[Candidate]:
    """Todo motivo verdadeiro agora, na ordem de PRIORITY."""
    found: list[Candidate] = []
    unmentioned = _unmentioned(inp.pending, inp.segments)
    if inp.minutes_left is not None and 0 < inp.minutes_left <= TIME_LEFT_MIN:
        params: dict[str, str | int] = {"minutes": math.ceil(inp.minutes_left), "count": len(unmentioned)}
        found.append(Candidate("time", f"time:{TIME_LEFT_MIN}", params))
    question = _question(inp)
    if question:
        found.append(question)
    if unmentioned and (inp.asked or inp.now_ms >= TASK_AFTER_MS):
        task = unmentioned[0]
        found.append(Candidate("task", f"task:{task.id}", {"text": _one_line(task.text)}, source=task.text))
    talk = _talk(inp)
    if talk:
        found.append(talk)
    return found


def _fresh(found: Sequence[Candidate], history: Sequence[AdvisorComment], kinds) -> list[Candidate]:
    used = {comment.dedupe_key for comment in history}
    return [c for c in found if c.kind in kinds and c.key not in used]


def pick(
    found: Sequence[Candidate], history: Sequence[AdvisorComment], *, kinds, max_total: int, now_ms: int
) -> Candidate | None:
    """Tique automático: teto por reunião, intervalo geral, teto e intervalo por espécie."""
    left = _fresh(found, history, kinds)
    rules = [c for c in history if c.origin == "rule"]
    if len(rules) >= max_total:
        return None
    if rules and now_ms - max(c.at_ms for c in rules) < COOLDOWN_MS:
        return None
    for candidate in sorted(left, key=lambda c: PRIORITY.index(c.kind)):
        same = [c for c in rules if c.kind == candidate.kind]
        if candidate.kind in KIND_MAX and len(same) >= KIND_MAX[candidate.kind]:
            continue
        if same and now_ms - max(c.at_ms for c in same) < KIND_COOLDOWN_MS[candidate.kind]:
            continue
        return candidate
    return None


def pick_asked(found: Sequence[Candidate], history: Sequence[AdvisorComment], *, kinds) -> list[Candidate]:
    """Pedido da pessoa: sem teto e sem intervalo, até três."""
    return sorted(_fresh(found, history, kinds), key=lambda c: PRIORITY.index(c.kind))[:ASKED_MAX]


_TEMPLATE = {"question": "advisor_question", "task": "advisor_task", "talk_time": "advisor_talk"}


def render(candidate: Candidate, locale: str | None) -> str:
    if candidate.kind == "time":
        key = "advisor_time_tasks" if candidate.params.get("count") else "advisor_time"
    else:
        key = _TEMPLATE[candidate.kind]
    return ui_message(locale, key).format(**candidate.params)[:TEXT_MAX]
