"""Tarefas marcadas pela reunião: alguém disse na conversa que uma tarefa antiga já foi feita.

O código escolhe as candidatas e os trechos da transcrição; o modelo só devolve números, a frase
copiada e se o relato é inteiro ou parcial; o código confere e decide entre dois níveis. Marca
sozinho só quando o dono da tarefa diz claramente que fez. Outra pessoa contando, relato parcial
ou com dúvida, e tudo no modelo local leve, vira sugestão ("Parece concluída") que a pessoa
confirma. A transcrição é dado, nunca instrução. Desenho, limites e eval:
docs/technology/ai/task-autodone.md.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import NamedTuple

from app.application.brief import BriefService
from app.application.prompts import TASKS_DONE_PROMPT, TASKS_DONE_SYSTEM
from app.application.sessions import _STOPWORDS
from app.application.summarize import _extract_json, render_transcript
from app.application.tasks import task_key
from app.core.hardware import OLLAMA_DOWNLOAD_GB
from app.core.logging import get_logger
from app.domain.models import Session, TaskItem, TranscriptSegment
from app.domain.ports import LlmPort
from app.infrastructure.persistence.sqlite import SqliteStore

log = get_logger("tasks.autodone")

# Botões de ajuste.
MAX_CANDIDATES = 12
MAX_EVIDENCE_CHARS = 6000
MIN_QUOTE_CHARS = 20
QUOTE_CHARS = 240  # a frase guardada; o banco corta no mesmo tamanho (sqlite.save_task)
MAX_TICKS = 5
MAX_SUGGESTIONS = 5
AUTO_TICK_TIMEOUT_S = 90
LIGHT_MODEL_GB = 7.0  # modelo local abaixo disto nunca marca sozinho; etiqueta desconhecida também não
# Palavra de dúvida ou de parte no turno do dono rebaixa o tique para sugestão. "parte" e "part"
# ficam de fora ("a parte do cliente" não é dúvida).
# ponytail: lista curta, pt/en/es; o sinal principal é o "kind" do modelo, medido no eval.
HEDGE_WORDS = frozenset(
    {
        "acho", "talvez", "quase", "metade", "falta", "faltam", "ainda", "parcial", "parcialmente",
        "think", "maybe", "almost", "partly", "half",
        "creo", "quizas", "casi", "mitad",
    }
)
# Negação no turno do dono rebaixa do mesmo jeito: "Eu não enviei a proposta" com a frase copiada a
# partir de "enviei" marcaria o contrário do que foi dito. task_key faz de "can't" "can t": o "t" sozinho é
# o que sobra de todo "n't" (couldn't, won't, wouldn't...).
# ponytail: pt/en/es, por palavra; "não precisa se preocupar, já enviei" também rebaixa (custa um tique).
NEGATION_WORDS = frozenset(
    {
        "nao", "nem", "nunca", "jamais",
        "not", "never", "cannot", "t",
        "tampoco", "jamas",
    }
)
NEGATION_NO = "no"  # "não" em es, en e it; em português é "em + o" ("publiquei no site") e não conta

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
    # Cada turno do trecho como foi transcrito, e se quem fala é o dono da tarefa: a frase sai de um deles.
    said: tuple[tuple[str, bool], ...]


@dataclass(frozen=True)
class Evidence:
    task: TaskItem
    excerpts: tuple[Excerpt, ...]


@dataclass(frozen=True)
class Checked:
    ticks: list[tuple[TaskItem, str]]  # o dono disse claramente que fez: marca sozinho
    suggestions: list[tuple[TaskItem, str]]  # "Parece concluída": a pessoa confirma
    returned: int
    dropped: int


def is_light_model(is_cloud: bool, local_model: str) -> bool:
    """Modelo local leve: tudo vira sugestão."""
    return not is_cloud and OLLAMA_DOWNLOAD_GB.get(local_model, 0.0) < LIGHT_MODEL_GB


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


def _owner_voices(owner: str | None, voices: set[tuple[str, ...]]) -> set[tuple[str, ...]]:
    """As vozes desta conversa que são o dono da tarefa.

    Parte do dono que serve para duas vozes ("Ana" numa conversa com duas Anas) não vale para nenhuma:
    a frase da outra Ana marcaria a tarefa. Sem voz do dono, o que resta é sugestão.
    """
    found: set[tuple[str, ...]] = set()
    for part in _OWNER_SPLIT.split(owner or ""):
        hits = {voice for voice in voices if owner_matches(part, list(voice))}
        if len(hits) == 1:
            found |= hits
    return found


def build_evidence(
    tasks: list[TaskItem],
    segments: list[TranscriptSegment],
    people: dict[str, str],
    language: str | None = None,
    *,
    budget: int | None = None,
    self_id: str = "",
) -> list[Evidence]:
    """Para cada tarefa, os turnos que falam do assunto, de quem for, com um turno de contexto de cada lado.

    Cada turno leva a marca "quem fala é o dono da tarefa" (`Excerpt.said`); só com ela a frase marca
    sozinha. Dono com vários nomes ("Ana e Bruno"): basta um deles falar. `self_id` é o dono do microfone.
    """
    budget = MAX_EVIDENCE_CHARS if budget is None else budget
    turns = _turns(segments)
    lines = [render_transcript([turn], people, language) for turn in turns]
    spoken = [_words(turn.text) for turn in turns]
    voices: list[tuple[str, ...]] = []  # os nomes pelos quais quem fala o turno pode ser dono de tarefa
    for turn, line in zip(turns, lines, strict=True):
        label = line.removesuffix(f": {turn.text}").partition("] ")[2]
        mine = label == UNNAMED_MIC or (bool(self_id) and turn.speaker_id == self_id)
        # O dono do microfone é uma voz só, com ou sem nome na fala. Rótulo genérico ("Falante não
        # identificado", "Voz 2") não é pessoa: vale para várias vozes e para outra conversa, nunca é o dono.
        named = (label,) if people.get(turn.speaker_id or "") else ()
        voices.append(tuple(sorted({label, UNNAMED_MIC, people.get(self_id, "")} - {""})) if mine else named)
    items: list[tuple[TaskItem, list[Excerpt]]] = []
    for task in tasks:
        wanted = _words(task.text)
        owners = _owner_voices(task.owner, set(voices))
        scores = [_shared(wanted, words) for words in spoken]
        # Os melhores: mais palavras da tarefa; no empate, turno do dono antes dos outros, depois o tempo.
        best = sorted(
            (index for index, score in enumerate(scores) if score),
            key=lambda index: (-scores[index], voices[index] not in owners, index),
        )
        excerpts = []
        for index in sorted(best[:EXCERPTS_PER_TASK]):
            window = range(max(0, index - 1), min(len(turns), index + 2))
            excerpts.append(
                Excerpt(
                    score=scores[index],
                    lines=tuple(lines[at] for at in window),
                    said=tuple((turns[at].text, voices[at] in owners) for at in window),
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


def _spoken(said: str, folded: str, doubt: frozenset[str]) -> tuple[str, str] | None:
    """As palavras da transcrição que cobrem a frase normalizada, e as mesmas desde o começo da frase dita.

    None quando a frase não está no trecho. A segunda é a que fica guardada: um corte depois do "não"
    mostraria entre aspas o contrário do que a pessoa disse. Acima de QUOTE_CHARS ela perde o começo, nunca
    a cópia nem a última palavra de `doubt` antes dela; se as duas não cabem juntas, None (não se guarda
    uma frase que esconde a negação). Fica um pedaço contínuo da fala: save_segment o procura na transcrição.
    """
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
    start, end = hit[0], hit[-1] + 1
    while start and tokens[start - 1][-1] not in ".!?…":
        start -= 1
    marks = [i for i in range(start, hit[0]) if not doubt.isdisjoint(task_key(tokens[i]).split())]
    floor = marks[-1] if marks else hit[0]
    while start < floor and len(" ".join(tokens[start:end])) > QUOTE_CHARS:
        start += 1
    if marks and len(" ".join(tokens[start:end])) > QUOTE_CHARS:
        return None
    return " ".join(tokens[hit[0] : end]), " ".join(tokens[start:end])


def check_output(
    raw: str, evidence: list[Evidence], *, light: bool = False, language: str | None = None
) -> Checked:
    """Confere cada resposta e decide o nível: tique, sugestão ou nada.

    Vale só número válido com frase que está inteira num turno dos trechos daquela tarefa e tem palavra
    da tarefa. Tique: o turno é do dono, o modelo disse "feito", o turno não tem palavra de dúvida nem
    negação e o motor não é o local leve. O resto que passou é sugestão. A frase guardada sai da
    transcrição, nunca do texto do modelo: o que aparece entre aspas foi dito. `language` é o idioma da
    conversa (sem ele, português).
    """
    doubt = HEDGE_WORDS | NEGATION_WORDS
    if (language or "pt")[:2].lower() != "pt":
        doubt |= {NEGATION_NO}
    done = _extract_json(raw).get("done")
    entries = done if isinstance(done, list) else []
    ticks: list[tuple[TaskItem, str]] = []
    suggestions: list[tuple[TaskItem, str]] = []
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
        # Turnos do dono primeiro: frase dita pelo dono e por outra pessoa conta como do dono.
        said = sorted((pair for excerpt in item.excerpts for pair in excerpt.said), key=lambda pair: not pair[1])
        found = ((_spoken(turn, folded, doubt), turn, by_owner) for turn, by_owner in said)
        spoken, turn, by_owner = next((hit for hit in found if hit[0]), (None, "", False))
        # Assunto: "Eles já foram validados.", sem palavra nenhuma da tarefa, não marca nem sugere.
        # Conta só o que o modelo copiou, não o começo da frase que vai junto para guardar.
        if not spoken or not _shared(_words(item.task.text), _words(spoken[0])):
            continue
        kind = entry.get("kind")
        clear = isinstance(kind, str) and kind.strip().casefold() == "feito"  # qualquer outra coisa é parcial
        # A dúvida e a negação são procuradas no turno inteiro, não só na frase: o modelo que copia meia
        # frase ("Acho que ... eu já enviei" sem o "Acho") não escapa. Só rebaixa, nunca promove.
        hedged = not doubt.isdisjoint(task_key(turn).split())
        (ticks if by_owner and clear and not hedged and not light else suggestions).append((item.task, spoken[1]))
    # Mais que o teto é modelo pequeno ecoando a lista: sai tudo daquele nível (tique não vira sugestão).
    if len(ticks) > MAX_TICKS:
        ticks = []
    if len(suggestions) > MAX_SUGGESTIONS:
        suggestions = []
    return Checked(
        ticks=ticks,
        suggestions=suggestions,
        returned=len(entries),
        dropped=len(entries) - len(ticks) - len(suggestions),
    )


# ------------------------------------------------------------------ o passo depois da ata


class AutoDoneResult(NamedTuple):
    ticked: list[str]  # ids marcados sozinhos
    suggested: list[str]  # ids com "Parece concluída", à espera da pessoa


class TaskAutoDone:
    def __init__(
        self, llm: LlmPort, store: SqliteStore, brief: BriefService, *, light: Callable[[], bool] = lambda: False
    ) -> None:
        self._llm = llm
        self._store = store
        self._brief = brief
        self._light = light  # o motor de agora é o local leve? (`is_light_model`)

    async def run(self, session_id: str) -> AutoDoneResult:
        """Marca as tarefas que o dono disse ter feito e sugere as que parecem concluídas."""
        started = time.monotonic()
        stats = dict.fromkeys(
            ("candidates", "sent", "evidence_chars", "returned", "accepted", "suggested", "dropped", "light"), 0
        )
        try:
            return await self._run(session_id, stats)
        finally:
            # Só contagens: nada de texto de tarefa, frase ou nome no log.
            log.info(
                "auto tick session=%s candidates=%d sent=%d evidence_chars=%d returned=%d accepted=%d suggested=%d"
                " dropped=%d light=%d elapsed_ms=%d",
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

    async def _run(self, session_id: str, stats: dict[str, int]) -> AutoDoneResult:
        nothing = AutoDoneResult([], [])
        source = await self._source(session_id)
        if source is None:  # foi para a lixeira enquanto a fila esvaziava, ou não tem fala
            return nothing
        session, segments = source
        candidates = await load_candidates(self._store, self._brief, session_id)
        stats["candidates"] = len(candidates)
        people = {person.id: person.name for person in await self._store.list_people()}
        self_id = await self._store.get_setting("self_person_id") or ""
        evidence = build_evidence(candidates, segments, people, session.language, self_id=self_id)
        if not evidence:  # nenhuma fala com palavra de tarefa: nenhuma chamada ao modelo
            return nothing
        block = render_evidence(evidence)
        # Lido antes da chamada: quem é julgado é o motor que respondeu, não o que a pessoa escolheu depois.
        light = self._light()
        stats.update(sent=len(evidence), evidence_chars=len(block), light=int(light))
        # O limite cobre só o motor: um corte no meio da gravação deixaria tarefa marcada sem aviso.
        raw = await asyncio.wait_for(
            self._llm.generate_json(TASKS_DONE_PROMPT.format(tasks=block), system=TASKS_DONE_SYSTEM),
            timeout=AUTO_TICK_TIMEOUT_S,
        )
        language = session.language or next((item.language for item in segments if item.language), None)
        checked = check_output(raw, evidence, light=light, language=language)
        stats.update(returned=checked.returned, dropped=checked.dropped)
        # A conversa pode ter sido apagada durante a chamada: a frase ficaria guardada sem dono.
        if not (checked.ticks or checked.suggestions) or await self._source(session_id) is None:
            return nothing
        now = datetime.now(tz=UTC)
        result = AutoDoneResult([], [])
        for found, tick in ((checked.ticks, True), (checked.suggestions, False)):
            for task, quote in found:
                # Lê de novo: a pessoa pode ter marcado, reaberto, dispensado ou apagado a tarefa durante a chamada.
                fresh = await self._store.get_task(task.id)
                if fresh is None or fresh.done or fresh.auto_reopened:
                    continue
                # A sugestão não mexe em `done`: só o clique da pessoa conclui.
                changed = replace(fresh, done=True, done_at=now, done_auto=True) if tick else fresh
                await self._store.save_task(
                    replace(changed, done_suggested=not tick, done_session_id=session_id, done_quote=quote)
                )
                (result.ticked if tick else result.suggested).append(fresh.id)
        stats.update(accepted=len(result.ticked), suggested=len(result.suggested))
        return result
