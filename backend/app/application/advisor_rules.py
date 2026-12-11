"""Regras do Conselheiro (spec docs/specs/advisor.md, S2, S4 e S5). Puro: sem I/O, sem modelo.

Um comentário só copia fala dita, o texto de uma tarefa que já existe ou uma linha registrada em outra conversa
(S4: ata, tarefa, fala). S5: a resposta de fora (`outside`) passa antes pelo portão de saída (`outbound_question`)
e depois pela checagem de saída (`safe_answer`, `clean_plain`); o código decide, não o prompt.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from app.application.task_autodone import _STOPWORDS, _same, _words
from app.application.tasks import task_key
from app.core.i18n import ui_message
from app.core.textclean import clean_line
from app.domain.models import (
    ADVISOR_KINDS,
    ADVISOR_TEXT_MAX,
    AdvisorComment,
    TaskItem,
    TranscriptSegment,
)

KINDS = ADVISOR_KINDS
PRIORITY = ("time", "fact", "recall", "outside", "question", "suggestion", "task", "talk_time")

TASK_AFTER_MS = 15 * 60_000
TIME_LEFT_MIN = 10
QUESTION_WAIT_MS = 40_000
OUTSIDE_WAIT_MS = 15_000  # advisor 2.6.1 S5.5: a resposta de fora espera menos
OUTSIDE_ANSWER_WINDOW_MS = 20_000  # e só uma fala logo depois, ligada à pergunta, conta como resposta
QUESTION_LOOKBACK_MS = 180_000
QUESTION_MIN_WORDS = 5
ANSWER_MIN_WORDS = 3
TALK_MS = 4 * 60_000
TALK_FRESH_MS = 20_000
COOLDOWN_MS = 180_000  # só entre dois avisos fixos (NUDGE_KINDS); resposta ou lembrança não segura aviso
NUDGE_KINDS = ("time", "question", "task", "talk_time")
KIND_COOLDOWN_MS = {"time": 0, "question": 300_000, "task": 600_000, "talk_time": 900_000,
                    "recall": 120_000, "fact": 120_000, "outside": 120_000, "suggestion": 180_000}
KIND_MAX = {"time": 1, "task": 2, "talk_time": 2, "fact": 3}  # sem conta para recall, question, suggestion
# Advisor 2.6.1 S4: sem teto total. Espaço mínimo e rajada (não valem para `time`): no máximo 3 em 5 minutos.
MIN_GAP_MS = 30_000
BURST_MAX = 3
BURST_WINDOW_MS = 300_000
ASKED_MAX = 3
TEXT_MAX = ADVISOR_TEXT_MAX  # 800: abertura do modelo (~58) + citação inteira (advisor 2.6.1 S7)
QUOTE_MAX = 600  # uma linha de ata ou fala inteira; acima disso _one_line corta no fim de frase
TAG_WORDS = {"né", "certo", "tá", "ok", "sabe", "entendeu", "right", "verdad", "vero", "oder", "non", "да"}

# S4: lembrança (recall) e fato diferente do registro (fact), sem modelo.
RECALL_WAIT_MS = 10_000
RECALL_MIN_SHARED = 2  # palavras de conteúdo em comum, no mínimo
RECALL_MIN_SPECIFIC = 2  # fala com menos palavras de conteúdo (depois de _FILLER) não nomeia assunto: sem busca
RECALL_MIN_RATIO = 0.5  # e pelo menos esta parte das palavras da pergunta
RECORD_MIN_WORDS = 4  # linha de ata menor é título
SEGMENT_MIN_WORDS = 6
FACT_WAIT_MS = 10_000
FACT_MIN_WORDS = 6
FACT_MIN_SHARED = 3
# Advisor 2.6.1 S2, estágio 2: palavra rara (em poucas atas) conta mais que palavra comum.
RARE_DF_FLOOR = 2
RARE_DF_SHARE = 0.15
RECALL_FAR_MIN_SHARED = 3  # fala de outra reunião, ou reunião sem proximidade: prova forte
RECALL_FAR_MIN_RARE = 2
CHECK_TOP = 3  # registros que vão para a checagem do modelo
CHECK_SAME_MAX = 2  # no máximo 2 da mesma conversa
SOURCE_RANK = ("decision", "task", "minutes", "segment")
# ponytail: três listas de palavras comuns (sessions._STOPWORDS). Outra língua: as palavras de função dela num
# conjunto local, as linhas dela no C49, e depois em RECORD_LANGS.
RECORD_LANGS = ("pt", "en", "es")
ACRONYM_CHARS = 3
WORD_CHARS = 4
STEM_CHARS = 6  # palavra de 6+ letras casa com toda palavra que começa com ela
SUFFIX_MAX = 2  # palavra de 4 ou 5 letras só casa com ela + até 2 letras ("custo" e "custos", não "corporativa")
# Verbos comuns (pt/en/es, dobrados) que casam com quase toda ata: teste ao vivo de 2026-12-04, "possa" e
# "passar" lembraram uma reunião sem relação. Só para recall e fact.
_COMMON_VERBS = frozenset(
    """
    possa possam posso podemos podem pode poder pude passar passa passou passam ficar fica ficou ficam fazer
    faz fez fazem feito tinha tinham temos tenho estar estao esteve estamos falar falou dizer disse diz
    achar acho achou vamos vai vem vir dar deu ver viu sabe saber sei acontece acontecer existe existir
    make made does doing going know think said says come came take took want seem seems
    puede pueden hacer hace hizo tener tiene tengo estoy decir dice dijo creo pasar pasa paso
    """.split()  # noqa: SIM905 (mesmo formato de sessions._STOPWORDS)
)
# Advisor 2.6.1 S2, estágio 1: palavras que não nomeiam assunto ("mais alguma coisa da parte de vocês?").
# Só para recall e fact (content_words).
_FILLER = frozenset(
    """
    alguem alguma algum alguns coisa coisas parte gente pessoal ponto pontos questao duvida duvidas assunto tipo
    forma jeito vezes hoje ontem amanha semana agora ainda tambem entao tudo nada mais menos muito pouco certo
    beleza obrigado obrigada tchau esquecendo esqueci
    something anything nothing everything thing things part today tomorrow yesterday week else more also thanks
    guys okay right sure
    algo alguien alguna alguno cosa cosas parte hoy ayer manana semana mas tambien entonces todo nada gracias vale
    """.split()  # noqa: SIM905
)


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
    proximity: int = 0  # 0 a 4: pasta, série e pessoas da conversa (advisor_recall.load); só o número
    feedback: int = 0  # Sim e Não sobre comentários que citaram a conversa (S6)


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
    outside_path: str | None = None  # S5: web | cloud | local; None, sem resposta de fora
    df: Mapping[str, int] = field(default_factory=dict)  # S2: em quantas conversas a palavra está escrita
    docs: int = 0  # conversas com registro escrito


@dataclass(frozen=True)
class Candidate:
    kind: str
    key: str  # chave única na sessão
    params: dict[str, str | int]  # só: quote, text, minutes, count
    seek_ms: int | None = None
    source: str | None = field(default=None, compare=False)  # texto cru da fonte; só para o insert guardado
    record: Record | None = field(default=None, compare=False)  # S4: o registro citado
    ask: str | None = field(default=None, compare=False)  # S5: a pergunta que sai do PC; nunca gravada
    options: tuple[Record, ...] = field(default=(), compare=False)  # S2: até CHECK_TOP registros, o primeiro é record


def _one_line(text: str, limit: int = QUOTE_MAX) -> str:
    """Uma linha até `limit`, nunca cortada no meio da frase: no último fim de frase (. ; ! ?) da segunda metade,
    senão na última palavra inteira, com "…" dentro do limite."""
    line = " ".join(text.split())
    if len(line) <= limit:
        return line
    head = line[: limit + 1]
    end = max(head.rfind(mark) for mark in (". ", "; ", "! ", "? "))
    if end >= limit // 2:
        return head[:end] if head[end] == ";" else head[: end + 1]
    return line[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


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


def _answers(later: TranscriptSegment, q: TranscriptSegment, window_ms: int | None) -> bool:
    """Outra pessoa respondeu. Com `window_ms` (resposta de fora, S5.5): começou até window_ms depois da pergunta e
    divide uma palavra de conteúdo com ela ou tem um número."""
    if speaker_key(later) == speaker_key(q) or _word_count(later.text) < ANSWER_MIN_WORDS:
        return False
    # Fala sem rótulo na mesma fonte não prova que outra pessoa respondeu.
    if not (later.speaker_id or later.speaker_cluster or later.source != q.source):
        return False
    if window_ms is None:
        return True
    if later.start_ms - q.end_ms > window_ms:
        return False
    asked = content_words(q.text)
    return any(ch.isdigit() for ch in later.text) or any(
        _close(word, other) for word in content_words(later.text) for other in asked
    )


# Pergunta de muleta no fim ("..., tá bom?", "né?", "certo?") não pede resposta: sai antes do teste do "?".
_TAG_TAIL = re.compile(
    r"[\s,;.…-]*\b(?:t[aá] bom|t[aá] certo|t[aá]|n[eé]|certo|ok|okay|beleza|entendeu|sabe|right|verdad|vero|oder|"
    r"non|да)\s*\?+\s*$",
    re.IGNORECASE,
)


def untag(text: str) -> str:
    """A fala sem a pergunta de muleta do fim: "Eu mandei o e-mail, tá bom?" -> "Eu mandei o e-mail"."""
    return _TAG_TAIL.sub("", text.strip())


def _unanswered(inp: RuleInput, *, mine_too: bool, wait_ms: int = QUESTION_WAIT_MS, answer_ms: int | None = None):
    """Perguntas sem resposta há `wait_ms`, da mais nova para a mais velha. `answer_ms`: ver _answers."""
    segments = list(inp.segments)
    for index in range(len(segments) - 1, -1, -1):
        q = segments[index]
        if inp.now_ms - q.end_ms > QUESTION_LOOKBACK_MS:
            break
        text = untag(q.text)
        if (inp.mine(q) and not mine_too) or not text.endswith("?") or _word_count(text) < QUESTION_MIN_WORDS:
            continue
        last = re.sub(r"[^\w]", "", text.split()[-1].casefold())
        if last in TAG_WORDS or inp.now_ms - q.end_ms < wait_ms:
            continue
        if any(_answers(later, q, answer_ms) for later in segments[index + 1 :]):
            continue
        yield q


def _question(inp: RuleInput) -> Candidate | None:
    for q in _unanswered(inp, mine_too=False):
        return Candidate("question", f"question:{q.id}", {"quote": _one_line(q.text)}, q.start_ms, q.text)
    return None


def _outside(inp: RuleInput) -> Candidate | None:
    """S5: a pergunta sem resposta (a da própria pessoa também) que passa o portão de saída."""
    if inp.outside_path is None or not inp.can_tell_user:
        return None
    for q in _unanswered(inp, mine_too=True, wait_ms=OUTSIDE_WAIT_MS, answer_ms=OUTSIDE_ANSWER_WINDOW_MS):
        ask = outbound_question(q.text, lang=q.language or inp.lang, names=inp.names)
        if ask is not None:
            return Candidate("outside", f"outside:{q.id}", {}, q.start_ms, ask=ask)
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


# ------------------------------------------------------------------ advisor 2.7: pergunta para quem usa o app

ADDRESSED_LOOKBACK_MS = 120_000
ADDRESSED_USER_WORDS = 8  # a pessoa já falou isso depois da pergunta: respondeu
ADDRESSED_OTHER_WORDS = 4  # outra voz falou isso depois da pergunta: alguém respondeu
_YOU = frozenset({"voce", "vc", "tu"})  # singular; "vocês" é o grupo
_ASK_VERBS = frozenset({"pode", "podia", "poderia", "consegue", "acha", "explica", "comenta", "manda"})
# ponytail: palavras comuns fora de _STOPWORDS que ficam a uma letra de um nome; crescer pelo log.
_NEAR_NAME = frozenset({"dessa", "desse"})


def self_tokens(name: str) -> frozenset[str]:
    """Palavras do nome de quem usa o app que valem como chamado ("Raul Tessa" -> {"raul", "tessa"})."""
    return frozenset(word for word in task_key(name).split() if len(word) >= 3 and word not in _STOPWORDS)


def _one_edit(left: str, right: str) -> bool:
    """Até uma troca, falta ou sobra de letra."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right, strict=True)) <= 1
    short, long_ = sorted((left, right), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _calls_user(word: str, tokens: frozenset[str]) -> bool:
    """O nome dito, ou como a transcrição costuma errar: contido ("atessa" tem "tessa") ou a uma letra (5+).
    Palavra comum nunca é o nome mal ouvido ("essa", "dessa" perto de "tessa": teste ao vivo 2.7)."""
    if word not in tokens and (word in _STOPWORDS or word in _NEAR_NAME):
        return False
    for token in tokens:
        if word == token:
            return True
        if min(len(word), len(token)) >= 4 and (token in word or word in token):
            return True
        if min(len(word), len(token)) >= 5 and _one_edit(word, token):
            return True
    return False


def _sounds_like(word: str, tokens: frozenset[str]) -> bool:
    """Para a máscara, mais estreito que _calls_user: igual, ou contém o nome com até 2 letras a mais ("atessa").
    # ponytail: palavra comum que contém o nome ("prosa" por "Rosa") também vira [VOCÊ]; lista de exceções se
    aparecer no log."""
    return any(
        word == token or (len(token) >= 4 and token in word and len(word) - len(token) <= 2) for token in tokens
    )


def addressed_to_user(
    segments: Sequence[TranscriptSegment], mine: Callable[[TranscriptSegment], bool], tokens: frozenset[str],
    now_ms: int, others: Sequence[str] = (),
) -> TranscriptSegment | None:
    """A última fala de outra pessoa nos últimos 2 minutos que chama quem usa o app (nome ou "você") e pergunta ou
    pede algo ("?" ou pode, consegue, acha...) e ainda pendente: a pessoa não falou 8 palavras desde então, nenhuma
    outra voz falou 4 palavras (alguém respondeu) e quem perguntou não perguntou depois ao grupo ou, com vocativo,
    a outra pessoa do cadastro (seguiu adiante). Essas duas contas valem só contra a voz da pergunta achada: fala
    mais velha de outra voz não encerra a busca. Fala sem
    voz (speaker_id e speaker_cluster vazios) não conta como outra voz. O nome inteiro de outra pessoa do cadastro
    (`others`) sai antes: "Marina Tessa, pode revisar?" não chama Raul Tessa."""
    others_keys = [f" {task_key(name)} " for name in others if task_key(name)]
    # (primeiro nome, nome cadastrado sem a empresa depois de " - ") de cada outra pessoa; nunca o nome de quem usa
    # o app ("José Ramos" não vale quando quem usa o app é José).
    others_names = []
    for name in others:
        key = task_key(name.split(" - ")[0])
        first = key.split()[0] if key else ""
        if len(first) >= 2 and first not in tokens:
            others_names.append((first, key))
    said = 0
    later: dict[str, int] = {}  # palavras de cada voz depois da fala olhada
    asked_again: set[str] = set()  # vozes que depois perguntaram ao grupo ou a outra pessoa
    for segment in reversed(segments):
        if now_ms - segment.end_ms > ADDRESSED_LOOKBACK_MS:
            break
        if mine(segment):
            said += _word_count(segment.text)
            if said >= ADDRESSED_USER_WORDS:
                return None
            continue
        voice = segment.speaker_id or segment.speaker_cluster
        text = untag(segment.text)
        key = f" {task_key(text)} "
        for other in others_keys:
            key = key.replace(other, " ")
        words = key.split()
        named = any(_calls_user(word, tokens) for word in words)
        if not named and _YOU.intersection(words) and not _other_addressee(text, others_names, tokens):
            named = True  # "você" sem outra pessoa nomeada na fala
        if named and ("?" in text or bool(_ASK_VERBS.intersection(words))):
            if voice and (voice in asked_again or any(n >= ADDRESSED_OTHER_WORDS for v, n in later.items() if v != voice)):
                return None  # outra voz respondeu, ou quem perguntou seguiu; as perguntas mais velhas também já passaram
            return segment
        if voice:
            later[voice] = later.get(voice, 0) + _word_count(segment.text)
            if "?" in text and ("voces" in words or _other_addressee(text, others_names, tokens)):
                asked_again.add(voice)  # pergunta nova ao grupo ou vocativo a outra pessoa
    return None


def _other_addressee(text: str, others_names: Sequence[tuple[str, str]], tokens: frozenset[str]) -> bool:
    """O "você" é de outra pessoa só com vocativo de alguém do cadastro: (a) a fala começa com o primeiro nome ou o
    nome cadastrado e vírgula ("Fábio, você...", "Fábio Amaral, você..."); (b) em qualquer ponto da fala, um trecho
    entre vírgula e outra vírgula ou "?" é uma palavra só: o primeiro nome, ou o começo dele escrito com maiúscula
    ("..., Fábio, que a gente...", ", Bê?" -> Bernardo; ", pô?" e ", só?" em minúscula não). Nome como sujeito ou
    dentro de um trecho maior ("Fábio disse que você...", "Como o Fábio disse, você...") não tira a pergunta de quem
    usa o app. Sobrenome e empresa nunca contam.
    # ponytail: vocativo fora do cadastro (", Carlos?") ainda conta como pergunta ao usuário; cadastro resolve."""
    head, comma, _ = text.partition(",")
    if comma and task_key(head) in {key for pair in others_names for key in pair}:
        return True
    firsts = {first for first, _key in others_names}
    for raw in re.findall(r",\s*([^,?.!;:]+?)\s*(?=[,?])", text):
        word = task_key(raw)
        if not word or " " in word or _calls_user(word, tokens):
            continue
        if word in firsts or (len(word) >= 2 and raw[:1].isupper() and any(f.startswith(word) for f in firsts)):
            return True
    return False


# ------------------------------------------------------------------ S4: registros de outras conversas


# Marca de tempo ("14:09", "(02:39)", "[00:06]") não é número de fato. Versão ("2.0") continua número:
# decisão do CEO de 2026-12-04, a regra de versão comia "R$ 1.200.000".
_TIME_MARK = re.compile(r"[\[(]?\b\d{1,2}:\d{2}(?::\d{2})?\b[\])]?")


def numbers(text: str) -> frozenset[str]:
    """Cada sequência de dígitos, sem zero à esquerda, fora marcas de tempo:
    "15/12 às 09h" -> {"15", "12", "9"}; "dedicada? 14:09" -> {}."""
    text = _TIME_MARK.sub(" ", text)
    return frozenset(str(int(run)) for run in re.findall(r"\d+", text))


def _asks(text: str) -> bool:
    """Linha que termina em pergunta, mesmo com marca de tempo depois: "...dedicada? 14:09"."""
    return _TIME_MARK.sub(" ", text).rstrip().endswith("?")


def _name_words(names: Sequence[str]) -> set[str]:
    return {word for name in names for word in task_key(name).split()}


def content_words(text: str, names: Sequence[str] = ()) -> set[str]:
    """Palavras de 4+ letras fora das palavras comuns, mais siglas de 3 letras escritas em maiúsculas ("RAG",
    não "rag" nem "Der"), menos as palavras de todo nome do cadastro (sem busca por pessoa)."""
    out: set[str] = set()
    for raw in re.findall(r"[^\W_]+", text):
        for word in task_key(raw).split():
            if word.isdigit() or word in _STOPWORDS or word in _COMMON_VERBS or word in _FILLER:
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


def _close(left: str, right: str) -> bool:
    """Mesma palavra, ou a mais curta é começo da outra e tem STEM_CHARS+ letras ou só perde até SUFFIX_MAX
    letras: "custo" e "custos", "contrato" e "contratos" casam; "possa" e "possibilidade", "corpo" e
    "corporativa" não. Mais estreito que task_autodone._same: melhor perder que citar errado."""
    short, long_ = sorted((left, right), key=len)
    if short == long_:
        return True
    if len(short) < WORD_CHARS or not long_.startswith(short):
        return False
    return len(short) >= STEM_CHARS or len(long_) - len(short) <= SUFFIX_MAX


def doc_freq(records: Sequence[Record]) -> tuple[dict[str, int], int]:
    """S2: df[palavra] = conversas cujo registro escrito (ata, tarefa) tem a palavra; e quantas conversas têm um.
    # ponytail: só registros escritos; palavra comum na fala e nunca escrita conta como rara. Upgrade: df de
    segments_fts se o eval mostrar erro."""
    seen: dict[str, set[str]] = {}
    sessions: set[str] = set()
    for record in records:
        if record.kind == "segment":
            continue
        sessions.add(record.session_id)
        for word in content_words(record.text):
            seen.setdefault(word, set()).add(record.session_id)
    return {word: len(ids) for word, ids in seen.items()}, len(sessions)


def _match(wanted: set[str], record: Record, names: Sequence[str], df: Mapping[str, int], docs: int) -> tuple[int, int]:
    """(palavras da fala achadas no registro, quantas delas são raras)."""
    bar = max(RARE_DF_FLOOR, math.floor(RARE_DF_SHARE * docs))
    have = content_words(record.text, names)
    shared = rare = 0
    for word in wanted:
        hits = [other for other in have if _close(word, other)]
        if hits:
            shared += 1
            rare += any(df.get(other, 0) <= bar for other in hits)
    return shared, rare


def _ranked(scored: list[tuple[int, Record]]) -> list[Record]:
    """Nota, depois SOURCE_RANK, depois a mais nova; até CHECK_TOP, no máximo CHECK_SAME_MAX da mesma conversa."""
    order = sorted(scored, key=lambda item: (item[0], -SOURCE_RANK.index(item[1].kind), item[1].started_at),
                   reverse=True)
    out: list[Record] = []
    for _score, record in order:
        if record in out or sum(r.session_id == record.session_id for r in out) >= CHECK_SAME_MAX:
            continue
        out.append(record)
        if len(out) == CHECK_TOP:
            break
    return out


def _score(shared: int, rare: int, record: Record) -> int:
    return 2 * rare + (shared - rare) + record.proximity + record.feedback


def recall_for(
    text: str, records: Sequence[Record], names: Sequence[str] = (), *, df: Mapping[str, int] | None = None,
    docs: int = 0,
) -> list[Record]:
    """S2, estágios 1 e 2: os registros candidatos, do melhor para o pior (vazio: sem busca ou nada casa)."""
    wanted = content_words(text, names)
    if len(wanted) < RECALL_MIN_SPECIFIC:
        return []
    scored = []
    for record in records:
        if _asks(record.text) or (record.kind == "segment" and ("?" in record.text
                                                                or _word_count(record.text) < SEGMENT_MIN_WORDS)):
            continue  # pergunta antiga (ata ou fala; na fala, "?" em qualquer lugar) ou fala curta não é resposta
        shared, rare = _match(wanted, record, names, df or {}, docs)
        if record.kind != "segment" and record.proximity >= 1:
            ok = shared >= RECALL_MIN_SHARED and shared >= RECALL_MIN_RATIO * len(wanted) and rare >= 1
        else:
            ok = shared >= RECALL_FAR_MIN_SHARED and rare >= RECALL_FAR_MIN_RARE
        if ok:
            scored.append((_score(shared, rare, record), record))
    return _ranked(scored)


def fact_for(
    text: str, records: Sequence[Record], names: Sequence[str] = (), *, df: Mapping[str, int] | None = None,
    docs: int = 0,
) -> list[Record]:
    """Registros escritos (ata ou tarefa) do mesmo assunto com números e nenhum número em comum com a fala."""
    wanted, said = content_words(text, names), numbers(text)
    scored = []
    for record in records:
        if record.kind == "segment" or _asks(record.text):
            continue  # fala antiga é conversa, pergunta não é fato escrito
        written = numbers(record.text)
        if not written or written & said:
            continue
        shared, rare = _match(wanted, record, names, df or {}, docs)
        if shared >= FACT_MIN_SHARED and rare >= 1:
            scored.append((_score(shared, rare, record), record))
    return _ranked(scored)


def _is_question(text: str) -> bool:
    text = untag(text)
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


def _from_record(kind: str, key: str, segment: TranscriptSegment, found: list[Record]) -> Candidate:
    record = found[0]
    return Candidate(kind, key, {"quote": _one_line(record.text)}, segment.start_ms, record.raw, record,
                     options=tuple(found))


def _recall(inp: RuleInput) -> Candidate | None:
    for q in reversed(inp.segments):
        age = inp.now_ms - q.end_ms
        if age > QUESTION_LOOKBACK_MS:
            break
        if (age < RECALL_WAIT_MS and not inp.asked) or not _is_question(q.text):
            continue
        if record_lang(q.language, inp.lang) is None:
            continue
        found = recall_for(q.text, inp.records.get(q.id, ()), inp.names, df=inp.df, docs=inp.docs)
        if found:
            return _from_record("recall", f"recall:{q.id}", q, found)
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
        found = fact_for(s.text, inp.records.get(s.id, ()), inp.names, df=inp.df, docs=inp.docs)
        if found:
            return _from_record("fact", f"fact:{s.id}", s, found)
    return None


# ------------------------------------------------------------------ S5: resposta de fora (D6)

MODEL_LANGS = ("pt", "en", "es")  # as línguas de _INSIDE e _JUDGEMENT
LOCAL_ANSWER = True  # portão G2 passou em 2026-12-04 (qwen2.5:3b); False: o motor local fica no modelo fixo
OUTBOUND_MAX = 200
OUTBOUND_DIGITS_MAX = 8
ANSWER_MAX = 320  # resposta de 22 palavras inteira (S7)

_INSIDE = {
    "pt": [
        "eu", "me", "mim", "meu", "minha", "meus", "minhas", "comigo", "tu", "te", "ti", "teu", "tua", "teus",
        "tuas", "contigo", "você", "vocês", "nós", "nos", "nosso", "nossa", "nossos", "nossas", "conosco",
        "gente", "seu", "sua", "seus", "suas", "ele", "ela", "eles", "elas", "dele", "dela", "deles", "delas",
        "lhe", "lhes", "convosco", "vosso", "vossa", "vossos", "vossas", "consigo"
    ],
    "en": [
        "i", "me", "my", "mine", "you", "your", "yours", "we", "us", "our", "ours", "he", "him", "his", "she",
        "her", "hers", "they", "them", "their", "theirs", "myself", "yourself", "yourselves", "ourselves",
        "himself", "herself", "themselves"
    ],
    "es": [
        "yo", "me", "mi", "mis", "mío", "mía", "tú", "tu", "tus", "tuyo", "tuya", "te", "vos", "usted",
        "ustedes", "nosotros", "nosotras", "nos", "nuestro", "nuestra", "nuestros", "nuestras", "vosotros",
        "él", "ella", "ellos", "ellas", "su", "sus", "suyo", "suya", "le", "les", "vosotras", "vuestro", "vuestra",
        "vuestros", "vuestras", "consigo", "conmigo", "contigo"
    ],
}
_CURRENCY_WORDS = {
    "pt": ["reais", "dolar", "dolares", "euro", "euros", "libra", "libras"],
    "en": ["dollar", "dollars", "euro", "euros", "pound", "pounds", "bucks", "reais"],
    "es": ["peso", "pesos", "dolar", "dolares", "euro", "euros", "reales"],
}
_MAGNITUDE_WORDS = {
    "pt": {"mil", "milhao", "milhoes", "bilhao", "bilhoes", "k"},
    "en": {"thousand", "thousands", "million", "millions", "billion", "billions", "k"},
    "es": {"mil", "millon", "millones", "billon", "billones", "k"},
}
_CURRENCY_MARKS = ("r$", "us$", "$", "€", "£")
_CURRENCY_CODES = {"usd", "brl", "eur"}
# Rótulo de voz sem nome (summarize.VOICE_WORD) e "Pessoa N".
_VOICE_LABEL = re.compile(r"\b(?:voz|pessoa|speaker|voce|stimme|voix|голос)\s*\d+\b")
# Juízo sobre pessoa: humor, caráter e saúde; temas da LGPD art. 5 II; nota. Comparado dobrado (sem acento).
_JUDGEMENT = {
    "pt": ("nervos", "irritad", "mentind", "mentiros", "ansios", "agressiv", "incompet", "estressad", "deprimid",
           "doente", "doenca", "burr", "partido", "eleitor", "eleicao", "religi", "igreja", "sindica", "sexual"),
    "en": ("nervous", "angry", "lying", "liar", "anxious", "aggressiv", "incompet", "stressed", "depressed",
           "sick", "illness", "stupid", "politic", "voter", "election", "religio", "church", "unioniz",
           "labor union", "trade union", "sexual"),
    "es": ("nervios", "enojad", "irritad", "mintiend", "mentiros", "ansios", "agresiv", "incompet", "estresad",
           "deprimid", "enferm", "estupid", "partido", "elector", "eleccion", "religi", "iglesia", "sindica",
           "sexual"),
}
# Saúde (LGPD art. 11, CEO D7), lida só por sensitive(): clean_plain não a lê, então uma resposta sobre o
# diagnóstico de um sistema não é recusada. Palavra ou começo de palavra, dobrada, as três línguas sempre.
# Precisão antes de alcance: "diagnóstico", "atestado", "médico" e "hospital" sozinhos ficam de fora (bug, licitação,
# cliente da área da saúde, "hospitality"); só entram com a palavra que os faz de saúde. O mesmo vale para
# "deficiência" (do sistema), "afastado" (o risco), "exame" (da proposta), "luto" (o verbo) e "INSS" (folha):
# só com a palavra que os liga a uma pessoa ou à saúde.
_HEALTH_WORDS = (
    # pt
    r"cancer\w*", r"cirurgi\w*", r"atestado medic\w*", r"licenca medica", r"licenca maternidade", r"gravid\w*",
    r"gestant\w*", r"terap\w*", r"quimio\w*", r"fisioterap\w*", r"psicoterap\w*", r"radioterap\w*",
    r"internad[oa]s?", r"internacao", r"hospitaliz\w*", r"remedio\w*", r"medicac\w*", r"medicament\w*",
    r"depressao", r"depressiv\w*", r"ansiedade", r"hiv", r"psiquiatr\w*", r"psicolog[oa]s?", r"diabet\w*",
    r"tumor\w*", r"infarto", r"avc", r"covid\w*", r"gripad[oa]s?", r"diagnosticad[oa]s? com",
    r"burnout", r"consulta medica", r"exames? de (?:sangue|imagem|urina)", r"afastad[oa]s? (?:pelo inss|por saude)",
    r"autis\w*", r"tdah", r"adhd", r"pcd", r"pessoas? com deficiencia",
    r"deficiencia (?:fisica|auditiva|visual|intelectual|mental)",
    r"deficientes? (?:fisic|auditiv|visua|intelectua|menta)\w*", r"abortos?", r"falec\w*", r"(?:de|em) luto",
    r"(?:crise|crises|ataque|ataques) de panico", r"dengue",
    # en
    r"surger\w*", r"surgical", r"surgeon\w*", r"medical (?:certificate|leave|note)", r"sick (?:leave|note|day)\w*",
    r"pregnan\w*", r"maternity leave", r"therap\w*", r"chemo\w*", r"hospitalis\w*", r"medication\w*",
    r"depression", r"anxiety", r"psychiatr\w*", r"diagnosed with", r"tumou?rs?",
    r"doctor s appointment", r"blood tests?", r"miscarriage\w*", r"passed away", r"bereave\w*",
    r"panic attacks?", r"(?:person|people) with (?:a )?disabilit\w*",
    # es
    r"cirugi\w*", r"certificado medico", r"baja medica", r"licencia medica", r"embaraz\w*", r"internacion",
    r"medicacion\w*", r"depresion", r"ansiedad", r"vih",
    r"cita medica", r"analisis de sangre", r"fallec\w*", r"discapacitad[oa]s?", r"personas? con discapacidad",
)
_HEALTH = re.compile(r"\b(?:" + "|".join(_HEALTH_WORDS) + r")\b")
_SCORE = re.compile(r"\d+\s*/\s*10\b|\d+\s*%")
_DOMAIN = re.compile(r"[\w-]+\.[^\W\d_]{2,}", re.IGNORECASE)
_TAGS = re.compile(r"</?\s*(?:pergunta|afirmacao)\s*>", re.IGNORECASE)


def _lang(code: str | None) -> str:
    return (code or "").split("-")[0].lower()


def availability(*, provider: str, has_key: bool, accepted: bool) -> str:
    """Advisor 2.6.1 S1 (CEO D4): o Conselheiro só roda com OpenAI, chave e aviso aceito. Um só lugar decide."""
    if provider != "openai":
        return "needs_openai"
    if not has_key:
        return "needs_key"
    return "ok" if accepted else "needs_notice"


def outside_path(
    *, provider: str, cloud_ok: bool, web_on: bool, heavy: bool, ui_lang: str
) -> Literal["web", "cloud", "local"] | None:
    """Qual caminho responde: as seis linhas da tabela "Which path" da spec."""
    if _lang(ui_lang) not in MODEL_LANGS:
        return None
    if provider == "openai":
        if not cloud_ok:
            return None
        return "web" if web_on else "cloud"
    return "local" if LOCAL_ANSWER and not heavy else None


def digit_total(text: str) -> int:
    return sum(ch.isdigit() for ch in text)


def digit_run(text: str) -> int:
    """Maior grupo de dígitos, juntando ponto, traço, barra, espaço e parêntese entre dois dígitos."""
    joined = re.sub(r"(?<=\d)[.\-/ ()]+(?=\d)", "", text)
    return max((len(run) for run in re.findall(r"\d+", joined)), default=0)


def _folded_names(names: Sequence[str], min_len: int = 3) -> set[str]:
    """Palavras dos nomes do cadastro, fora as palavras comuns. A máscara usa min_len=2 ("Bo"); o portão de saída
    fica em 3 para não recusar pergunta por "Li" ou "Do"."""
    return {word for word in _name_words(names) if len(word) >= min_len and word not in _STOPWORDS}


def _names_person(text: str, names: Sequence[str]) -> bool:
    """Nome do cadastro (dobrado, palavra inteira) ou rótulo de voz."""
    folded = task_key(text)
    return bool(set(folded.split()) & _folded_names(names)) or bool(_VOICE_LABEL.search(folded))


def _inside(tokens: list[str], lang: str) -> bool:
    """Palavra da lista, só por igualdade (2.6.1 S5.2): "contrato" não é "contigo", "deletar" não é "dele"."""
    words = _INSIDE[lang]
    exact = {task_key(word) for word in words if word != "él"}  # "él" dobrado é o artigo "el"
    return any((token == "él" and "él" in words) or task_key(token) in exact for token in tokens)


def _money(text: str, tokens: list[str], lang: str) -> bool:
    lowered = text.lower()
    currency = any(mark in lowered for mark in _CURRENCY_MARKS) or any(
        task_key(token) in _CURRENCY_CODES or task_key(token) in _CURRENCY_WORDS[lang] for token in tokens
    )
    if not currency:
        return False
    split = [task_key(part) for token in tokens for part in re.findall(r"\d+|\D+", token)]
    magnitude = any(
        split[i].isdigit() and split[i + 1] in _MAGNITUDE_WORDS[lang] for i in range(len(split) - 1)
    )
    return digit_total(text) >= 4 or magnitude


def outbound_question(text: str, *, lang: str, names: Sequence[str]) -> str | None:
    """O texto que pode sair do PC, ou None ("não enviar"). Código, não prompt (spec: Outbound gate)."""
    return outbound_question_why(text, lang=lang, names=names)[0]


def outbound_question_why(text: str, *, lang: str, names: Sequence[str]) -> tuple[str | None, str]:
    """Como outbound_question, mais o passo que recusou (`gate:*`, para o log e o status; nunca o texto)."""
    line = _TAGS.sub(" ", text)
    line = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", line).split())
    lang = _lang(lang)
    if lang not in _INSIDE:
        return None, "gate:lang"
    if _word_count(line) < QUESTION_MIN_WORDS:
        return None, "gate:short"
    if len(line) > OUTBOUND_MAX:
        return None, "gate:long"
    if _names_person(line, names):
        return None, "gate:name"
    if sensitive(line):  # L-15: saúde, religião, política, sindicato... de qualquer das três línguas
        return None, "gate:person"
    tokens = re.findall(r"[^\W_]+", line.lower())
    if _inside(tokens, lang):
        return None, "gate:inside"
    lowered = line.lower()
    if "@" in line or "http" in lowered or "www." in lowered:
        return None, "gate:link"
    if re.search(r"\d{5,}", line) or digit_total(line) >= OUTBOUND_DIGITS_MAX:
        return None, "gate:digits"
    if _money(line, tokens, lang):
        return None, "gate:money"
    return line, ""


def clean_plain(text: str, *, locale: str, names: Sequence[str]) -> str | None:
    """Uma linha de texto simples, ou None. Vale para a resposta simples e para a da web."""
    line = next((item for item in text.splitlines() if item.strip()), "")
    line = " ".join(re.sub(r"[\x00-\x1f\x7f*_#{}\"“”]", " ", line).split())
    # '**digladiar**:' virou 'digladiar :'. O francês mantém o espaço antes de ; : ! ?
    line = re.sub(r" +([.,…)\]])" if _lang(locale) == "fr" else r" +([.,;:!?…)\]])", r"\1", line)
    if not line:
        return None
    lowered = line.lower()
    if "http" in lowered or "www." in lowered or any(ch in line for ch in "`<>@"):
        return None
    if _DOMAIN.search(line) or digit_run(line) >= 8 or _names_person(line, names):
        return None
    folded = task_key(line)
    if any(stem in folded for stem in _JUDGEMENT.get(_lang(locale), ())) or _SCORE.search(line):
        return None
    return line


def cut_sentence(text: str, limit: int) -> str | None:
    """Corta no último fim de frase dentro do limite; sem fim de frase, None. Menos de 3 palavras: None."""
    if len(text) > limit:
        head = text[: limit + 1]
        end = max(head.rfind(mark) for mark in (". ", "! ", "? "))
        if end < 0:
            return None
        text = head[: end + 1]
    return text if _word_count(text) >= 3 else None


def safe_answer(raw: str, *, locale: str, names: Sequence[str]) -> str | None:
    """Checagem de saída da resposta simples (os dois motores): JSON com dois `true` literais e um texto limpo."""
    return safe_answer_why(raw, locale=locale, names=names)[0]


def safe_answer_why(raw: str, *, locale: str, names: Sequence[str]) -> tuple[str | None, str]:
    """Como safe_answer, mais o código curto da recusa para o log (nunca o texto)."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None, "json"
    if not isinstance(data, dict) or not isinstance(data.get("resposta", ""), str):
        return None, "json"
    if data.get("geral") is not True or data.get("sei") is not True:
        return None, "declined"
    answer = data.get("resposta")
    text = clean_plain(answer, locale=locale, names=names) if isinstance(answer, str) else None
    text = cut_sentence(text, ANSWER_MAX) if text else None
    return (text, "") if text else (None, "clean")


# ------------------------------------------------------------------ advisor 2.6.1 S2: dado sensível, máscara, checagem


def sensitive(text: str) -> bool:
    """L-4: o texto (dobrado) tem um radical de _JUDGEMENT ou uma palavra de _HEALTH de qualquer das três línguas.
    Lista, não classificador."""
    folded = task_key(text)
    return any(stem in folded for stems in _JUDGEMENT.values() for stem in stems) or bool(_HEALTH.search(folded))


_ALL_CURRENCY_WORDS = frozenset(word for words in _CURRENCY_WORDS.values() for word in words)
_ALL_MAGNITUDE = sorted(
    {word for words in _MAGNITUDE_WORDS.values() for word in words}
    | {"milhão", "milhões", "bilhão", "bilhões", "millón", "billón"},  # como foi dito, com acento
    key=len, reverse=True,
)
_MONEY_RUN = re.compile(r"\d+(?:[.,]\d+)*(?:\s*(?:" + "|".join(_ALL_MAGNITUDE) + r")\b)?", re.IGNORECASE)
_DIGIT_RUN = re.compile(r"\d(?:[\d.\-/ ()]*\d)?")
_VOICE_RAW = re.compile(r"\b(?:voz|pessoa|speaker|voc[eê]|stimme|voix|голос)\s*\d+\b", re.IGNORECASE)


def _currency_line(line: str) -> bool:
    lowered = line.lower()
    if any(mark in lowered for mark in _CURRENCY_MARKS):
        return True
    words = set(task_key(line).split())
    return bool(words & _CURRENCY_CODES or words & _ALL_CURRENCY_WORDS)


@dataclass
class Masks:
    """Máscaras com índice de uma gravação (advisor 2.7): [P2], [valor1], [número1]. `back` desfaz a máscara só no
    PC, antes de mostrar; nada disso sai nem é gravado. Pessoa pré-registrada com 0 é quem usa o app: [VOCÊ]."""

    people: dict[str, int] = field(default_factory=dict)  # pessoa (nome dobrado) ou voz -> n do [Pn]
    back: dict[str, str] = field(default_factory=dict)  # token -> como foi dito
    me: frozenset[str] = frozenset()  # self_tokens: o nome de quem usa o app, também mal transcrito, vira [VOCÊ]

    def person(self, key: str, shown: str) -> str:
        n = self.people.setdefault(key, sum(v > 0 for v in self.people.values()) + 1)
        token = "[VOCÊ]" if n == 0 else f"[P{n}]"
        self.back.setdefault(token, shown)
        return token

    def value(self, kind: str, said: str) -> str:
        """O mesmo valor dito duas vezes ganha o mesmo token."""
        same = [token for token, original in self.back.items() if original == said and token.startswith(f"[{kind}")]
        if same:
            return same[0]
        token = f"[{kind}{1 + sum(token.startswith(f'[{kind}') for token in self.back)}]"
        self.back[token] = said
        return token

    def unknown(self, text: str) -> bool:
        return any(token not in self.back for token in re.findall(r"\[[^\[\]]*\]", text))

    def unmask(self, text: str) -> str:
        return re.sub(r"\[[^\[\]]*\]", lambda m: self.back.get(m.group(), m.group()), text)


# Só os tokens que a máscara escreve: "[R$ 45.000]" escrito no texto ainda é dinheiro.
_TOKEN = re.compile(r"(\[(?:P\d+|VOCÊ|nome|voz|link|valor\d*|número\d*|doc\d+)\])")


def mask_outbound(text: str, names: Sequence[str], lang: str = "", masks: Masks | None = None) -> str:
    """S2: máscara de toda linha que vai à checagem ou à sugestão. Não é anonimização (S8). Ordem da spec:
    controle, < e >, nomes do cadastro e rótulos de voz, links, dinheiro (três línguas sempre), números longos.
    `lang` fica na assinatura da spec; as tabelas das três línguas valem sempre. Com `masks` (sugestão, 2.7) o
    token tem índice e volta ao original na tela; sem, [nome], [valor] e [número]. O nome completo do cadastro vale
    antes da palavra solta; palavra de nome de duas pessoas ("Raul" de Raul Tessa e Raul Prado) vira [nome], que não
    volta (o modelo que a repete é recusado); o nome mal ouvido de quem usa o app só vale para palavra sem dono."""
    line = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())
    line = " ".join(line.replace("<", " ").replace(">", " ").split())  # espaço: "<b>Bo</b>" ainda mostra "Bo"
    folded_names = _folded_names(names, min_len=2)
    people = sorted(((task_key(full).split(), full) for full in names if task_key(full)), key=lambda p: -len(p[0]))
    owners: dict[str, set[str]] = {}
    for words, full in people:
        for word in words:
            owners.setdefault(word, set()).add(task_key(full))
    shown = {task_key(full): full for _words, full in people}

    def person(key: str) -> str:
        return masks.person(key, shown[key]) if masks is not None else "[nome]"

    def one(raw: str) -> str:
        word = task_key(raw)
        if word in folded_names:
            owned = owners.get(word, set())
            return person(next(iter(owned))) if len(owned) == 1 else "[nome]"
        if masks is not None and "[VOCÊ]" in masks.back and _sounds_like(word, masks.me):
            return "[VOCÊ]"  # "Atessa" por "Tessa": o nome mal ouvido também não sai
        return raw

    spans = list(re.finditer(r"[^\W_]+", line))
    keys = [task_key(m.group()) for m in spans]
    out, last, i = [], 0, 0
    while i < len(spans):
        size, token = 1, None
        for words, full in people:
            k = len(words)
            if k > 1 and masks is not None and keys[i:i + k] == words and all(
                not line[spans[j].end():spans[j + 1].start()].strip() for j in range(i, i + k - 1)
            ):
                size, token = k, person(task_key(full))
                break
        out += [line[last:spans[i].start()], token or one(spans[i].group())]
        last, i = spans[i + size - 1].end(), i + size
    line = "".join([*out, line[last:]])
    if masks is not None:
        line = re.sub(r"(\[(?:P\d+|VOCÊ)\])(?:\s+\1)+", r"\1", line)  # "Marina Prado": um token, não dois
    line = _VOICE_RAW.sub("[voz]", line)
    line = " ".join(
        "[link]" if "@" in tok or "://" in tok or "http" in tok.lower() or "www." in tok.lower() or _DOMAIN.search(tok)
        else tok
        for tok in line.split()
    )
    money = _currency_line(line)

    def numbers_out(part: str) -> str:
        if money:
            part = _MONEY_RUN.sub(lambda m: masks.value("valor", m.group()) if masks is not None else "[valor]", part)
        return _DIGIT_RUN.sub(
            lambda m: m.group() if digit_total(m.group()) < 5
            else masks.value("número", m.group()) if masks is not None else "[número]",
            part,
        )

    # O dígito de um token já posto ([P2], [valor1]) não é número dito.
    return "".join(part if i % 2 else numbers_out(part) for i, part in enumerate(_TOKEN.split(line)))


CHECK_MOTIVOS = {"mesmo_assunto": "check:ok", "assunto_diferente": "check:different", "generico": "check:generic",
                 "sem_utilidade": "check:not_useful", "sobre_pessoa": "check:person"}


def read_check(raw: str, n: int) -> tuple[int, str]:
    """Saída da checagem: (número do registro escolhido, código). Só (1..n, "check:ok") guarda comentário; todo o
    resto é (0, código), falha fechada."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return 0, "check:json"
    if not isinstance(data, dict):
        return 0, "check:json"
    choice, why = data.get("escolha"), data.get("motivo")
    if type(choice) is not int or not 0 <= choice <= n or why not in CHECK_MOTIVOS:
        return 0, "check:json"
    if why != "mesmo_assunto":
        return 0, CHECK_MOTIVOS[why]
    return (choice, "check:ok") if choice else (0, "check:none")


# ------------------------------------------------------------------ advisor 2.6.1 S3: sugestão para esta conversa

# Advisor 2.7 (CEO 2026-12-11): escuta a cada ~90 s, nunca só pelo relógio: precisa de 60 palavras novas.
SUGGEST_FIRST_MS = 90_000
SUGGEST_EVERY_MS = 90_000  # entre duas tentativas
SUGGEST_MIN_NEW_WORDS = 60  # trecho quieto não custa nada
SUGGEST_COOLDOWN_MS = 180_000  # depois de uma sugestão mostrada
SUGGEST_CALLS_MAX = 60  # chamadas por gravação
# Pergunta para quem usa o app: fura os três relógios acima, com piso próprio e teto próprio.
ADDRESSED_MIN_GAP_MS = 30_000
ADDRESSED_CALLS_MAX = 30
SUGGEST_TEXT_MAX = 480  # "Diga: ..." de 60 palavras inteiro
SUGGEST_REPEAT = 0.6
SUGGEST_BASE_WORDS = (3, 25)
SUGGEST_CATEGORIES = ("sem_dono", "ponto_aberto", "risco", "proximo_passo", "divergencia", "resposta", "contribuicao")
# Ordem ao grupo ("Definam", "Confirmem"): o Conselheiro fala com uma pessoa só. Primeira palavra em -em/-am.
# ponytail: só português, por terminação; lista por idioma se o espanhol ("Definan") aparecer no log.
_GROUP_KEEP = frozenset("tambem porem quem alguem ninguem ontem ordem homem jovem nuvem contem".split())

# Veredito sobre quem está certo (dobrado, começo de palavra).
_VERDICT = ("errad", "culpa", "mentiu", "tem razao", "esta cert",
            "is wrong", "is right", "fault", "lied", "to blame",
            "equivocad", "mintio", "tiene razon")
# Ação arriscada (dobrado, começo de palavra), as três línguas sempre. "codigo" sozinho não: é a palavra do dia a
# dia de reunião de software.
_RISKY = (
    "senha", "codigo de verificacao", "codigo de acesso", "codigo de seguranca", "codigo de confirmacao", "token",
    "sms", "pagamento", "pagar", "pague", "pix", "boleto", "transfer", "deposit", "cartao", "instal", "baixar",
    "baixe", "download", "clique", "clicar",
    "password", "passcode", "verification code", "access code", "security code", "confirmation code", "payment",
    "pay now", "wire transfer", "card number", "install", "log in", "login", "click",
    "contrasena", "codigo de verificacion", "codigo de acceso", "codigo de seguridad", "codigo de confirmacion",
    "clave de acceso", "pago", "tarjeta", "descarg", "clic",
)
_STARTS = re.compile(r"\b(?:" + "|".join(re.escape(stem) for stem in _VERDICT) + ")")
_RISKY_STARTS = re.compile(r"\b(?:" + "|".join(re.escape(stem) for stem in _RISKY) + r")|\b(?:otp|pin)\b")


def risky(text: str) -> bool:
    """Pede senha, código, pagamento, instalação, download ou clique. "otp" e "pin" só como palavra inteira."""
    return bool(_RISKY_STARTS.search(task_key(text)))


def _verdict_or_risky(text: str) -> bool:
    return bool(_STARTS.search(task_key(text))) or risky(text)


def group_order(text: str) -> bool:
    words = task_key(text).split()
    first = words[0] if words else ""
    return len(first) >= 6 and first.endswith(("em", "am")) and not first.endswith("gem") and first not in _GROUP_KEEP


def suggest_due(
    *, now_ms: int, words: int, calls: int, last_try_ms: int | None = None, last_try_words: int = 0,
    last_shown_ms: int | None = None, picked: bool = False, addressed: bool = False, addressed_calls: int = 0,
) -> bool:
    """Relógio da transcrição. `words`: palavras ditas até agora; `picked`: outra regra já falou neste tique.
    `addressed`: há uma pergunta nova para quem usa o app (o serviço confere que é outra fala)."""
    if picked:
        return False
    if addressed:
        return addressed_calls < ADDRESSED_CALLS_MAX and (
            last_try_ms is None or now_ms - last_try_ms >= ADDRESSED_MIN_GAP_MS
        )
    if calls >= SUGGEST_CALLS_MAX or now_ms < SUGGEST_FIRST_MS:
        return False
    if last_try_ms is not None and now_ms - last_try_ms < SUGGEST_EVERY_MS:
        return False
    if last_shown_ms is not None and now_ms - last_shown_ms < SUGGEST_COOLDOWN_MS:
        return False
    return words - last_try_words >= SUGGEST_MIN_NEW_WORDS


_ANY_TOKEN = re.compile(r"\[[^\[\]]*\]")  # o dígito de [P2] ou [valor1] não é número dito
_PERSON = re.compile(r"\[P\d+\]")
# A pessoa com quem se fala: logo depois de "Diga:" / "Pergunte:" (aspas opcionais) ou no fim, depois de vírgula.
_ADDRESSEE = re.compile(r"^[^\[\]:]{0,20}:\s*[\"“«„']?\s*\[P\d+\]|,\s*\[P\d+\]\s*[?!.]?[\"”»']?\s*$")


def _talks_about_person(masked: str) -> bool:
    """S3 (never against people): um [Pn] só vale como quem ouve a frase, no começo ou no fim; no meio é falar de
    alguém. Olha o texto ainda mascarado, porque depois do unmask o nome já voltou."""
    return len(_PERSON.findall(masked)) > len(_ADDRESSEE.findall(masked))


@dataclass(frozen=True)
class Suggestion:
    text: str
    category: str
    line: int  # índice da linha da janela que tem `base` (o segmento base)


def _repeats(text: str, shown: Sequence[str]) -> bool:
    mine = content_words(text)
    if not mine:
        return False
    for other in shown:
        theirs = content_words(other)
        if sum(any(_close(word, o) for o in theirs) for word in mine) >= SUGGEST_REPEAT * len(mine):
            return True
    return False


def read_suggestion(
    raw: str, window: Sequence[str], shown: Sequence[str], locale: str, names: Sequence[str], *,
    masks: Masks | None = None, excerpts: Sequence[str] = (),
) -> tuple[Suggestion | None, str]:
    """As checagens da S3, na ordem. `window`: as linhas enviadas (já mascaradas); `excerpts`: os trechos de documento
    enviados (já mascarados), que também ancoram `base` e números (line -1). Com `masks`, o texto volta ao original
    antes de veredito, risco, sensível e repetição; token que não foi enviado derruba."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None, "suggest:json"
    if not isinstance(data, dict) or data.get("tipo") not in ("silencio", "sugestao"):
        return None, "suggest:json"
    if data["tipo"] != "sugestao":
        return None, "suggest:silence"
    if data.get("categoria") not in SUGGEST_CATEGORIES:
        return None, "suggest:json"
    texto, base = data.get("texto"), data.get("base")
    masked = clean_plain(texto, locale=locale, names=names) if isinstance(texto, str) else None
    if masked is None or (masks.unknown(masked) if masks is not None else "[" in masked):
        return None, "suggest:clean"
    if _talks_about_person(masked):
        return None, "suggest:clean"
    text = masks.unmask(masked) if masks is not None else masked
    if _verdict_or_risky(text) or sensitive(text):
        return None, "suggest:clean"
    text = cut_sentence(text, SUGGEST_TEXT_MAX)
    if text is None or _word_count(text) < 5:
        return None, "suggest:clean"
    low, high = SUGGEST_BASE_WORDS
    key = task_key(base) if isinstance(base, str) and low <= _word_count(base) <= high else ""
    line = next((i for i, item in enumerate(window) if key and key in task_key(item)), None)
    if line is None and key and any(key in task_key(item) for item in excerpts):
        line = -1
    said = {run for item in (*window, *excerpts) for run in re.findall(r"\d+", _ANY_TOKEN.sub(" ", item))}
    if line is None or not set(re.findall(r"\d+", _ANY_TOKEN.sub(" ", masked))) <= said:
        return None, "suggest:ungrounded"
    if _lang(locale) == "pt" and group_order(text):  # ponytail: só pt; "Stream", "Program" em inglês não são ordem
        return None, "suggest:group"
    if _repeats(text, shown):
        return None, "suggest:repeat"
    return Suggestion(text, data["categoria"], line), ""


def candidates(inp: RuleInput) -> list[Candidate]:
    """Todo motivo verdadeiro agora, na ordem de PRIORITY."""
    found: list[Candidate] = [c for c in (_fact(inp), _recall(inp)) if c is not None]
    unmentioned = _unmentioned(inp.pending, inp.segments)
    if inp.minutes_left is not None and 0 < inp.minutes_left <= TIME_LEFT_MIN:
        params: dict[str, str | int] = {"minutes": math.ceil(inp.minutes_left), "count": len(unmentioned)}
        found.append(Candidate("time", f"time:{TIME_LEFT_MIN}", params))
    for candidate in (_outside(inp), _question(inp)):
        if candidate:
            found.append(candidate)
    if unmentioned and (inp.asked or inp.now_ms >= TASK_AFTER_MS):
        task = unmentioned[0]
        found.append(Candidate("task", f"task:{task.id}", {"text": _one_line(task.text)}, source=task.text))
    talk = _talk(inp)
    if talk:
        found.append(talk)
    return sorted(found, key=lambda c: PRIORITY.index(c.kind))


def record_key(source_session_id: str, source_id: str | None, quote: str) -> tuple[str, str]:
    """Identidade de um registro citado (advisor 2.6.1, backend.md B1.4): (conversa, id) quando há id; senão
    (conversa, task_key da citação), para a linha de ata. Mesma entrada dos dois lados: a citação gravada."""
    return (source_session_id, source_id) if source_id else (source_session_id, task_key(quote))


def _cites(comment: AdvisorComment, key: tuple[str, str]) -> bool:
    """O comentário cita este registro. Citação da 2.6.0 cortada com "…" casa pelo começo (palavras inteiras)."""
    if comment.kind not in ("recall", "fact") or not comment.source_session_id:
        return False
    quote = comment.quote or ""
    own = record_key(comment.source_session_id, comment.source_id, quote)
    if own == key:
        return True
    cut = comment.source_id is None and quote.endswith("…") and own[1]
    return bool(cut) and own[0] == key[0] and key[1].startswith(own[1] + " ")


# Uma fala: a pergunta fixa ou a resposta de fora, nunca as duas. A lembrança já respondeu à pergunta: sem o
# aviso fixo depois dela (a resposta de fora continua livre, S5.1).
_PAIR = {"question": ("outside", "recall"), "outside": ("question",)}


def _cited(record: Record, history: Sequence[AdvisorComment]) -> bool:
    key = record_key(record.session_id, record.source_id, _one_line(record.text))
    return any(_cites(comment, key) for comment in history)


def _fresh(found: Sequence[Candidate], history: Sequence[AdvisorComment], kinds) -> list[Candidate]:
    """Fora: espécie desligada, chave usada, o par pergunta/resposta de fora da mesma fala e registro já citado."""
    used = {comment.dedupe_key for comment in history}
    out = []
    for c in found:
        if c.kind not in kinds or c.key in used:
            continue
        if any(f"{other}:{c.key.split(':', 1)[1]}" in used for other in _PAIR.get(c.kind, ())):
            continue
        if c.record is not None:
            left = [r for r in (c.options or (c.record,)) if not _cited(r, history)]
            if not left:
                continue
            if left[0] is not c.record:
                c = replace(c, params={**c.params, "quote": _one_line(left[0].text)}, source=left[0].raw,
                            record=left[0], options=tuple(left))
            elif len(left) != len(c.options):
                c = replace(c, options=tuple(left))
        out.append(c)
    return out


def pick(
    found: Sequence[Candidate],
    history: Sequence[AdvisorComment],
    *,
    kinds,
    now_ms: int,
    pace: Mapping[str, int] | None = None,
) -> Candidate | None:
    """Tique automático (advisor 2.6.1 S4): espaço mínimo, rajada, intervalo entre avisos fixos, intervalo e conta
    por espécie. `pace` multiplica só o intervalo da espécie (S6), nunca uma conta. Comentário pedido não conta."""
    rules = [c for c in history if c.origin == "rule"]
    full = not room(history, now_ms=now_ms)
    recent = any(now_ms - c.at_ms < COOLDOWN_MS for c in rules if c.kind in NUDGE_KINDS)  # aviso depois de aviso
    for candidate in sorted(_fresh(found, history, kinds), key=lambda c: PRIORITY.index(c.kind)):
        kind = candidate.kind
        if kind != "time" and full:
            continue
        if recent and kind in NUDGE_KINDS:
            continue
        same = [c for c in rules if c.kind == kind]
        if kind in KIND_MAX and len(same) >= KIND_MAX[kind]:
            continue
        wait = KIND_COOLDOWN_MS[kind] * (pace or {}).get(kind, 1)
        if same and now_ms - max(c.at_ms for c in same) < wait:
            continue
        return candidate
    return None


def room(history: Sequence[AdvisorComment], *, now_ms: int, burst: bool = True) -> bool:
    """Teto de tela: 30 s desde o último comentário automático e no máximo 3 em 5 minutos (`burst`)."""
    ages = [now_ms - c.at_ms for c in history if c.origin == "rule"]
    if any(age < MIN_GAP_MS for age in ages):
        return False
    return not burst or sum(age < BURST_WINDOW_MS for age in ages) < BURST_MAX


def pick_asked(found: Sequence[Candidate], history: Sequence[AdvisorComment], *, kinds) -> list[Candidate]:
    """Pedido da pessoa: sem teto e sem intervalo, até três."""
    return sorted(_fresh(found, history, kinds), key=lambda c: PRIORITY.index(c.kind))[:ASKED_MAX]


# ------------------------------------------------------------------ advisor 2.6.1 S6: o que o "Sim" e o "Não" ensinam

FEEDBACK_WINDOW = 20  # respostas mais novas de cada espécie no fator de ritmo
FEEDBACK_ROWS_MAX = 200  # linhas respondidas lidas, todas as espécies (teto no lugar de decaimento)
FEEDBACK_NO = -2  # por "Não" num comentário que cita a conversa
FEEDBACK_YES_MAX = 2  # +1 por "Sim", no máximo +2


@dataclass(frozen=True)
class Learned:
    """Tudo o que o Conselheiro aprendeu, lido das linhas respondidas; nada guardado à parte. Sem pessoa, voz ou
    participante (L-6): só registro citado, conversa citada e espécie."""

    blocked: tuple[AdvisorComment, ...] = ()  # N1: "Não" que cita um registro; o registro não volta
    conversations: Mapping[str, int] = field(default_factory=dict)  # N2/Y1: conversa citada -> pontos na nota
    left_out: frozenset[str] = frozenset()  # N2: 2 "Não" e nenhum "Sim": a conversa sai da lembrança
    pace: Mapping[str, int] = field(default_factory=dict)  # N3/Y2: espécie -> 2 (intervalo dobrado)

    def blocks(self, record: Record) -> bool:
        return _cited(record, self.blocked)


def learned(rows: Sequence[AdvisorComment]) -> Learned:
    """Pura e sem relógio: as mesmas linhas, em qualquer ordem, dão o mesmo Learned (A-41). Mexe só em intervalo e
    nota, nunca em KIND_MAX nem em teto de custo."""
    answered = sorted((c for c in rows if c.relevant is not None), key=lambda c: (c.created_at, c.id), reverse=True)
    answered = answered[:FEEDBACK_ROWS_MAX]
    cites = [c for c in answered if c.kind in ("recall", "fact") and c.source_session_id]
    blocked = tuple(sorted((c for c in cites if c.relevant is False), key=lambda c: c.id))
    no: dict[str, int] = {}
    yes: dict[str, int] = {}
    for c in cites:
        votes = yes if c.relevant else no
        votes[c.source_session_id] = votes.get(c.source_session_id, 0) + 1
    conversations = {
        sid: FEEDBACK_NO * no.get(sid, 0) + min(yes.get(sid, 0), FEEDBACK_YES_MAX) for sid in no.keys() | yes.keys()
    }
    left_out = frozenset(sid for sid, count in no.items() if count >= 2 and not yes.get(sid))
    pace = {}
    for kind in {c.kind for c in answered}:
        newest = [c.relevant for c in answered if c.kind == kind][:FEEDBACK_WINDOW]
        n, y = newest.count(False), newest.count(True)
        if n >= 3 and n > 2 * y:
            pace[kind] = 2
    return Learned(blocked, conversations, left_out, pace)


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
