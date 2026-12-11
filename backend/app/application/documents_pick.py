"""Trechos de documento pelo assunto da conversa, não pelas palavras da pergunta (advisor 2.7).

"O que eu falo agora?" não tem assunto; os últimos minutos da reunião têm. Usado pelo chat ao vivo e pela
sugestão do Conselheiro.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from app.application.sessions import _STOPWORDS, _fold, _fts_query
from app.domain.models import DocumentChunk, TranscriptSegment


def live_terms(segments: Sequence[TranscriptSegment], k: int = 8) -> str:
    """As k palavras que mais aparecem na fala (4+ letras, sem as comuns; nome próprio e número contam dobrado),
    como consulta FTS5 "w1* OR w2*". Vazio quando não sobra nada."""
    counts: Counter[str] = Counter()
    for segment in segments:
        for raw in re.findall(r"[A-Za-zÀ-ÿ0-9]{4,}", segment.text):
            word = _fold(raw.lower())
            if word in _STOPWORDS:
                continue
            if len(word) >= 5 and word.endswith("s"):
                word = word[:-1]
            counts[word] += 2 if raw[0].isupper() or any(ch.isdigit() for ch in raw) else 1
    # ponytail: contagem simples; bm25 da própria fala se o termo comum dominar.
    return " OR ".join(f"{word}*" for word, _n in counts.most_common(k))


async def pick_chunks(store, document_ids: Sequence[str], query: str, n: int) -> list[DocumentChunk]:
    """Os n trechos que mais casam com `query` entre todos os documentos; nenhum acerto: o primeiro de cada um."""
    if not document_ids:
        return []
    chunks = await store.search_document_chunks(list(document_ids), query, limit=n) if query else []
    if chunks:
        return chunks
    return [chunk for document_id in document_ids for chunk in await store.first_document_chunks(document_id, 1)][:n]


async def talk_chunks(
    store, document_ids: Sequence[str], segments: Sequence[TranscriptSegment], n: int, question: str = ""
) -> list[DocumentChunk]:
    """pick_chunks pelo assunto destas falas (a sugestão do Conselheiro); com `question`, pelas palavras dela também,
    como o chat ao vivo."""
    query = " OR ".join(part for part in (_fts_query(question), live_terms(segments)) if part)
    return await pick_chunks(store, document_ids, query, n) if document_ids else []
