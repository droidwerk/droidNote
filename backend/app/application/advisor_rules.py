"""Regras do Conselheiro (spec docs/specs/advisor.md, S2 e S4). Puro: sem I/O, sem modelo.

Um comentário só copia fala dita, o texto de uma tarefa que já existe ou uma linha registrada em outra conversa
(S4: ata, tarefa, fala). Nenhum modelo nem nome de pessoa.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.application.task_autodone import _STOPWORDS, _same, _words
from app.application.tasks import task_key
from app.core.i18n import ui_message
from app.core.textclean import clean_line
from app.domain.models import ADVISOR_KINDS, AdvisorComment, TaskItem, TranscriptSegment

KINDS = ADVISOR_KINDS  # as espécies desta versão; `outside` chega na S5
ANSWER_KINDS = ("recall", "fact", "outside")
PRIORITY = ("time", "fact", "recall", "outside", "question", "task", "talk_time")

TASK_AFTER_MS = 15 * 60_000
TIME_LEFT_MIN = 10
QUESTION_WAIT_MS = 40_000
QUESTION_LOOKBACK_MS = 180_000
QUESTION_MIN_WORDS = 5
ANSWER_MIN_WORDS = 3
TALK_MS = 4 * 60_000
TALK_FRESH_MS = 20_000
COOLDOWN_MS = 180_000
KIND_COOLDOWN_MS = {"time": 0, "question": 300_000, "task": 600_000, "talk_time": 900_000,
                    "recall": 60_000, "fact": 120_000, "outside": 120_000}
KIND_MAX = {"time": 1, "task": 2, "talk_time": 2, "fact": 3}  # question, recall: só o teto total
ASKED_MAX = 3
TEXT_MAX = 200
QUOTE_MAX = 140
TAG_WORDS = {"né", "certo", "tá", "ok", "sabe", "entendeu", "right", "verdad", "vero", "oder", "non", "да"}

# S4: lembrança (recall) e fato diferente do registro (fact), sem modelo.
RECALL_WAIT_MS = 10_000
RECALL_MIN_SHARED = 2  # palavras de conteúdo em comum, no mínimo
RECALL_MIN_RATIO = 0.5  # e pelo menos esta parte das palavras da pergunta
RECORD_MIN_WORDS = 4  # linha de ata menor é título
SEGMENT_MIN_WORDS = 6
FACT_WAIT_MS = 10_000
FACT_MIN_WORDS = 6
FACT_MIN_SHARED = 3
SOURCE_RANK = ("decision", "task", "minutes", "segment")
# ponytail: três listas de palavras comuns (sessions._STOPWORDS). Outra língua: as palavras de função dela num
# conjunto local, as linhas dela no C49, e depois em RECORD_LANGS.
RECORD_LANGS = ("pt", "en", "es")
ACRONYM_CHARS = 3
WORD_CHARS = 4


@dataclass(frozen=True)
class Record:
    """Uma linha registrada em outra conversa: decisão ou linha da ata, tarefa, ou fala."""

    kind: str  # decision | minutes | task | segment
    session_id: str
    source_id: str | None  # id da tarefa ou da fala; None para a ata
    text: str  # limpa, uma linha
    started_at: datetime
    ms: int | None = None
    raw: str = field(default="", repr=False)  # texto da fonte como lido; só para o insert guardado, nunca em log


@dataclass(frozen=True)
class RuleInput:
    segments: Sequence[TranscriptSegment]  # a sessão inteira, em ordem
    now_ms: int  # relógio da transcrição
    mine: Callable[[TranscriptSegment], bool]
    can_tell_user: bool  # False: só microfone e sem dono do microfone
    pending: Sequence[TaskItem]
    minutes_left: float | None
    asked: bool = False  # verificação pedida pela pessoa
    records: Mapping[str, Sequence[Record]] = field(default_factory=dict)  # já buscados, por id da fala
    names: Sequence[str] = ()  # todos os nomes do cadastro de pessoas
    lang: str = ""  # idioma da sessão, quando a fala não tem


@dataclass(frozen=True)
class Candidate:
    kind: str
    key: str  # chave única na sessão
    params: dict[str, str | int]  # só: quote, text, minutes, count
    seek_ms: int | None = None
    source: str | None = field(default=None, compare=False)  # texto cru da fonte; só para o insert guardado
    record: Record | None = field(default=None, compare=False)  # S4: o registro citado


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


# ------------------------------------------------------------------ S4: registros de outras conversas


def numbers(text: str) -> frozenset[str]:
    """Cada sequência de dígitos, sem zero à esquerda: "15/12 às 09h" -> {"15", "12", "9"}."""
    return frozenset(str(int(run)) for run in re.findall(r"\d+", text))


def _name_words(names: Sequence[str]) -> set[str]:
    return {word for name in names for word in task_key(name).split()}


def content_words(text: str, names: Sequence[str] = ()) -> set[str]:
    """Palavras de 4+ letras fora das palavras comuns, mais siglas de 3 letras escritas em maiúsculas ("RAG",
    não "rag" nem "Der"), menos as palavras de todo nome do cadastro (sem busca por pessoa)."""
    out: set[str] = set()
    for raw in re.findall(r"[^\W_]+", text):
        for word in task_key(raw).split():
            if word.isdigit() or word in _STOPWORDS:
                continue
            if len(word) >= WORD_CHARS or (len(word) == ACRONYM_CHARS and raw.isalpha() and raw.isupper()):
                out.add(word)
    return out - _name_words(names)


def record_lang(segment_lang: str | None, session_lang: str | None) -> str | None:
    code = (segment_lang or session_lang or "").split("-")[0].lower()
    return code if code in RECORD_LANGS else None


def minutes_records(session_id: str, started_at: datetime, markdown: str, decisions: Sequence[str]) -> list[Record]:
    """Uma linha da ata por registro (4 palavras ou mais). É decisão quando bate com um item de `decisions`."""
    folded = [task_key(item) for item in decisions if task_key(item)]
    out = []
    for raw_line in markdown.splitlines():
        line = clean_line(raw_line)
        if len(line.split()) < RECORD_MIN_WORDS:
            continue
        key = task_key(line)
        kind = "decision" if any(key in item or item in key for item in folded) else "minutes"
        out.append(Record(kind, session_id, None, line, started_at, raw=markdown))
    return out


def _shared(wanted: set[str], record: Record, names: Sequence[str]) -> int:
    have = content_words(record.text, names)
    return sum(any(_same(word, other) for other in have) for word in wanted)


def _best(scored: list[tuple[int, Record]]) -> Record | None:
    if not scored:
        return None
    return max(scored, key=lambda item: (item[0], -SOURCE_RANK.index(item[1].kind), item[1].started_at))[1]


def recall_for(text: str, records: Sequence[Record], names: Sequence[str] = ()) -> Record | None:
    wanted = content_words(text, names)
    if len(wanted) < RECALL_MIN_SHARED:
        return None
    scored = []
    for record in records:
        if record.kind == "segment" and (
            _word_count(record.text) < SEGMENT_MIN_WORDS or record.text.rstrip().endswith("?")
        ):
            continue  # fala curta ou pergunta antiga não é resposta
        shared = _shared(wanted, record, names)
        if shared >= RECALL_MIN_SHARED and shared >= RECALL_MIN_RATIO * len(wanted):
            scored.append((shared, record))
    return _best(scored)


def fact_for(text: str, records: Sequence[Record], names: Sequence[str] = ()) -> Record | None:
    """Registro escrito (ata ou tarefa) do mesmo assunto com números e nenhum número em comum com a fala."""
    wanted, said = content_words(text, names), numbers(text)
    scored = []
    for record in records:
        if record.kind == "segment":
            continue  # fala antiga é conversa, não registro
        written = numbers(record.text)
        if not written or written & said:
            continue
        shared = _shared(wanted, record, names)
        if shared >= FACT_MIN_SHARED:
            scored.append((shared, record))
    return _best(scored)


def _is_question(text: str) -> bool:
    text = text.strip()
    if not text.endswith("?") or _word_count(text) < QUESTION_MIN_WORDS:
        return False
    return re.sub(r"[^\w]", "", text.split()[-1].casefold()) not in TAG_WORDS


def is_statement(text: str) -> bool:
    text = text.strip()
    return not text.endswith("?") and _word_count(text) >= FACT_MIN_WORDS and bool(numbers(text))


def lookup_wanted(segment: TranscriptSegment, kinds, session_lang: str | None) -> bool:
    """Passo 5b do serviço: esta fala precisa de busca nos registros?"""
    if record_lang(segment.language, session_lang) is None:
        return False
    return ("recall" in kinds and _is_question(segment.text)) or ("fact" in kinds and is_statement(segment.text))


def _from_record(kind: str, key: str, segment: TranscriptSegment, record: Record) -> Candidate:
    return Candidate(kind, key, {"quote": _one_line(record.text)}, segment.start_ms, record.raw, record)


def _recall(inp: RuleInput) -> Candidate | None:
    for q in reversed(inp.segments):
        age = inp.now_ms - q.end_ms
        if age > QUESTION_LOOKBACK_MS:
            break
        if (age < RECALL_WAIT_MS and not inp.asked) or not _is_question(q.text):
            continue
        if record_lang(q.language, inp.lang) is None:
            continue
        record = recall_for(q.text, inp.records.get(q.id, ()), inp.names)
        if record is not None:
            return _from_record("recall", f"question:{q.id}", q, record)
    return None


def _fact(inp: RuleInput) -> Candidate | None:
    for s in reversed(inp.segments):
        age = inp.now_ms - s.end_ms
        if age > QUESTION_LOOKBACK_MS:
            break
        if (age < FACT_WAIT_MS and not inp.asked) or not is_statement(s.text):
            continue
        if record_lang(s.language, inp.lang) is None:
            continue
        record = fact_for(s.text, inp.records.get(s.id, ()), inp.names)
        if record is not None:
            return _from_record("fact", f"fact:{s.id}", s, record)
    return None


def candidates(inp: RuleInput) -> list[Candidate]:
    """Todo motivo verdadeiro agora, na ordem de PRIORITY."""
    found: list[Candidate] = [c for c in (_fact(inp), _recall(inp)) if c is not None]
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
    return sorted(found, key=lambda c: PRIORITY.index(c.kind))


def _fresh(found: Sequence[Candidate], history: Sequence[AdvisorComment], kinds) -> list[Candidate]:
    used = {comment.dedupe_key for comment in history}
    return [c for c in found if c.kind in kinds and c.key not in used]


def pick(
    found: Sequence[Candidate], history: Sequence[AdvisorComment], *, kinds, max_total: int, now_ms: int
) -> Candidate | None:
    """Tique automático: teto por reunião, intervalo geral (não vale para resposta), teto e intervalo por espécie."""
    left = _fresh(found, history, kinds)
    rules = [c for c in history if c.origin == "rule"]
    if len(rules) >= max_total:
        return None
    recent = bool(rules) and now_ms - max(c.at_ms for c in rules) < COOLDOWN_MS
    for candidate in sorted(left, key=lambda c: PRIORITY.index(c.kind)):
        if recent and candidate.kind not in ANSWER_KINDS:
            continue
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
    elif candidate.kind == "recall" and candidate.record is not None:
        key = f"advisor_recall_{candidate.record.kind}"
    elif candidate.kind == "fact":
        key = "advisor_fact_record"
    else:
        key = _TEMPLATE[candidate.kind]
    return ui_message(locale, key).format(**candidate.params)[:TEXT_MAX]
