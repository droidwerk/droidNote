"""Busca do Conselheiro nos registros de outras conversas (spec docs/specs/advisor.md, S4). Local, sem modelo.

Atas, tarefas e falas das conversas fora da lixeira, menos a que está sendo gravada. O casamento e a escolha
ficam nas funções puras de advisor_rules. Nenhum texto daqui vai para log.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.application.advisor_rules import RECALL_MIN_SHARED, Record, content_words, minutes_records
from app.application.sessions import _fts_query
from app.application.tasks import task_key
from app.infrastructure.persistence.sqlite import SqliteStore


@dataclass(frozen=True)
class Sources:
    """O que se lê uma vez por tique: as conversas buscáveis e os registros escritos delas (ata e tarefas)."""

    started: Mapping[str, datetime]  # id da conversa -> início
    records: tuple[Record, ...]


def _one_line(text: str) -> str:
    return " ".join(text.split())


class AdvisorRecall:
    def __init__(self, store: SqliteStore) -> None:
        self._store = store

    async def load(self, *, exclude: str) -> Sources:
        # ponytail: lê todas as atas uma vez por tique que tem linha a buscar. Centenas de reuniões cabem; tabela
        # FTS das atas se um perfil mostrar.
        started = {s.id: s.started_at for s in await self._store.list_sessions() if s.id != exclude}
        records: list[Record] = []
        for session_id, notes, decisions in await self._store.list_minutes():
            if session_id in started:
                records += minutes_records(session_id, started[session_id], notes, decisions)
        for task in await self._store.list_tasks():
            if task.session_id in started:  # tarefa digitada sem conversa não tem reunião para citar
                records.append(Record("task", task.session_id, task.id, _one_line(task.text),
                                      started[task.session_id], raw=task.text))
        return Sources(started, tuple(records))

    async def records_for(self, text: str, sources: Sources, *, names: Sequence[str]) -> list[Record]:
        """Registros escritos mais as falas que a busca de texto acha. Nomes do cadastro saem da consulta."""
        name_words = {word for name in names for word in task_key(name).split()}
        kept = " ".join(raw for raw in re.findall(r"[^\W_]+", text) if not set(task_key(raw).split()) & name_words)
        speech: list[Record] = []
        # Com menos de RECALL_MIN_SHARED palavras de conteúdo nenhum registro casa: não busca.
        if sources.started and len(content_words(kept, names)) >= RECALL_MIN_SHARED:
            query = _fts_query(kept)
            hits = await self._store.search(query, session_ids=list(sources.started)) if query else []
            speech = [
                Record("segment", hit.session_id, hit.id, _one_line(hit.text), sources.started[hit.session_id],
                       ms=hit.start_ms, raw=hit.text)
                for hit in hits
                if hit.session_id in sources.started
            ]
        return list(sources.records) + speech
