"""Busca do Conselheiro nos registros de outras conversas (spec docs/specs/advisor.md, S4). Local, sem modelo.

Atas, tarefas e falas das conversas fora da lixeira, menos a que está sendo gravada. O casamento e a escolha
ficam nas funções puras de advisor_rules. Nenhum texto daqui vai para log.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.application.advisor_rules import (
    RECALL_MIN_SPECIFIC,
    Learned,
    Record,
    content_words,
    doc_freq,
    minutes_records,
)
from app.application.brief import TITLE_MATCH, title_similarity
from app.application.sessions import _fts_query
from app.application.tasks import task_key
from app.infrastructure.persistence.sqlite import SqliteStore

# Pessoas em comum valem +1 na proximidade, só dentro do número. False: +0, nada mais muda.
RECALL_PEOPLE_SIGNAL = True


@dataclass(frozen=True)
class Sources:
    """O que se lê uma vez por tique: as conversas buscáveis e os registros escritos delas (ata e tarefas).
    Sem id de pessoa e sem contagem de pessoas em comum: só o número da proximidade."""

    started: Mapping[str, datetime]  # id da conversa -> início
    records: tuple[Record, ...]
    proximity: Mapping[str, int] = field(default_factory=dict)  # id da conversa -> 0 a 4
    df: Mapping[str, int] = field(default_factory=dict)  # palavra -> conversas com ela num registro escrito
    docs: int = 0  # conversas com registro escrito
    feedback: Mapping[str, int] = field(default_factory=dict)  # id da conversa -> pontos do Sim e do Não (S6)
    langs: Mapping[str, str | None] = field(default_factory=dict)  # id da conversa -> idioma dela


def _one_line(text: str) -> str:
    return " ".join(text.split())


class AdvisorRecall:
    def __init__(self, store: SqliteStore) -> None:
        self._store = store

    async def load(self, *, exclude: str, learned: Learned | None = None) -> Sources:
        """`exclude`: a conversa gravada agora. `learned`: conversas com 2 "Não" e nenhum "Sim" ficam de fora (S6)."""
        # ponytail: lê todas as atas uma vez por tique que tem linha a buscar. Centenas de reuniões cabem; tabela
        # FTS das atas se um perfil mostrar.
        left_out = learned.left_out if learned else frozenset()
        sessions = await self._store.list_sessions()
        live = next((s for s in sessions if s.id == exclude), None)
        others = [s for s in sessions if s.id != exclude and s.id not in left_out]
        started = {s.id: s.started_at for s in others}
        titles = {s.id: s.title for s in others}
        records: list[Record] = []
        for session_id, notes, decisions in await self._store.list_minutes():
            if session_id in started:
                records += minutes_records(session_id, started[session_id], notes, decisions,
                                           titles[session_id])
        for task in await self._store.list_tasks():
            if task.session_id in started:  # tarefa digitada sem conversa não tem reunião para citar
                records.append(Record("task", task.session_id, task.id, _one_line(task.text),
                                      started[task.session_id], raw=task.text))
        df, docs = doc_freq(records)
        proximity = await self._proximity(live, others) if live is not None else {}
        feedback = dict(learned.conversations) if learned else {}
        langs = {s.id: s.language for s in others}
        records = [replace(r, proximity=proximity.get(r.session_id, 0), feedback=feedback.get(r.session_id, 0),
                           lang=langs[r.session_id]) for r in records]
        return Sources(started, tuple(records), proximity, df, docs, feedback, langs)

    async def _proximity(self, live, others) -> dict[str, int]:
        """Pasta em comum +2, mesma série pelo título +1, pessoas em comum +1 (regra de brief.py; o próprio
        usuário sai dos dois lados; sem `self_person_id`, +0 e a tabela de participantes nem é lida)."""
        ids = [s.id for s in others]
        tags = await self._store.tags_by_session_ids([live.id, *ids])
        folders = {tag.id for tag in tags.get(live.id, [])}
        self_id = await self._store.get_setting("self_person_id") or ""
        people: dict[str, set[str]] = {}
        if RECALL_PEOPLE_SIGNAL and self_id:
            people = await self._store.participant_ids_by_session([live.id, *ids])
        wanted = people.get(live.id, set()) - {self_id}
        out: dict[str, int] = {}
        for other in others:
            near = 2 if folders & {tag.id for tag in tags.get(other.id, [])} else 0
            near += title_similarity(live.title, other.title) >= TITLE_MATCH
            overlap = len(wanted & (people.get(other.id, set()) - {self_id}))
            near += overlap >= 2 or (overlap >= 1 and len(wanted) == 1)
            out[other.id] = near
        return out

    async def records_for(self, text: str, sources: Sources, *, names: Sequence[str]) -> list[Record]:
        """Registros escritos mais as falas que a busca de texto acha. Nomes do cadastro saem da consulta."""
        name_words = {word for name in names for word in task_key(name).split()}
        kept = " ".join(raw for raw in re.findall(r"[^\W_]+", text) if not set(task_key(raw).split()) & name_words)
        speech: list[Record] = []
        # Com menos de RECALL_MIN_SPECIFIC palavras de conteúdo (sem as de enchimento) a fala não nomeia assunto.
        if sources.started and len(content_words(kept, names)) >= RECALL_MIN_SPECIFIC:
            query = _fts_query(kept)
            hits = await self._store.search(query, session_ids=list(sources.started)) if query else []
            speech = [
                Record("segment", hit.session_id, hit.id, _one_line(hit.text), sources.started[hit.session_id],
                       ms=hit.start_ms, raw=hit.text, proximity=sources.proximity.get(hit.session_id, 0),
                       feedback=sources.feedback.get(hit.session_id, 0),
                       lang=hit.language or sources.langs.get(hit.session_id))
                for hit in hits
                if hit.session_id in sources.started
            ]
        return list(sources.records) + speech
