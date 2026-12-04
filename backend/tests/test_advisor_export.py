"""Conselheiro S2, ata e exportação (spec docs/specs/advisor.md: C30, C31)."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import docx
import pypdf
from httpx import AsyncClient

from app.application.brief import BriefService
from app.application.chat import ChatService
from app.application.export import export_docx, export_pdf
from app.application.memory import MemoryService
from app.application.sessions import SessionService
from app.application.summarize import SummarizeService
from app.application.tasks import TaskService
from app.domain.models import AdvisorComment, Summary
from app.infrastructure.persistence.sqlite import new_id
from tests.conftest import auth
from tests.test_mindmap_memory import MEMORY_JSON, _RecordingLlm, _series, _speech, _store, _summary

HEADING = "## Comentários do Conselheiro"
NOTE = "Comentários automáticos. Podem errar."
TEXT_A = "Uma pergunta ficou sem resposta: “Quem paga o frete da amostra?”"
TEXT_B = "Faltam 10 min para o fim marcado."


def _comment(session_id: str, at_ms: int, text: str, key: str) -> AdvisorComment:
    return AdvisorComment(id=new_id(), session_id=session_id, at_ms=at_ms, kind="question", text=text,
                          dedupe_key=key, origin="rule", created_at=datetime.now(tz=UTC))


async def _with_comments(tmp_path, *, minutes: bool = True):
    store = await _store(tmp_path)
    _previous, current = await _series(store)
    await _speech(store, current.id, [(1_000, "A tabela de clientes ficou pronta ontem.")])
    if minutes:
        await _summary(store, current.id, decisions=["Migração adiada"], overview="Fizemos a tabela.")
    await store.add_advisor_comment(_comment(current.id, 30 * 60_000 + 12_000, TEXT_A, "question:a"))
    await store.add_advisor_comment(_comment(current.id, 40 * 60_000, TEXT_B, "time:10"))
    return store, current


def _pdf_text(data: bytes) -> str:
    return " ".join(" ".join((page.extract_text() or "").split()) for page in pypdf.PdfReader(io.BytesIO(data)).pages)


def _docx_text(data: bytes) -> str:
    return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)


async def test_c30_markdown(tmp_path) -> None:
    store, current = await _with_comments(tmp_path)
    service = SessionService(store)
    for parts in ("all", "notes"):
        text = await service.export_markdown(current.id, "pt", parts=parts)
        assert HEADING in text and NOTE in text and f"- [30:12] {TEXT_A}" in text
    assert HEADING not in await service.export_markdown(current.id, "pt", parts="transcript")


async def test_c30_markdown_without_minutes(tmp_path) -> None:
    store, current = await _with_comments(tmp_path, minutes=False)
    text = await SessionService(store).export_markdown(current.id, "pt", parts="notes")
    assert HEADING in text and TEXT_B in text


async def test_c30_pdf_and_docx(tmp_path) -> None:
    store, current = await _with_comments(tmp_path)
    session = await store.get_session(current.id)
    segments = await store.list_segments(current.id)
    summary = await store.get_summary(current.id)
    comments = await store.list_advisor_comments(current.id)
    heading = HEADING.removeprefix("## ")
    for parts in ("all", "notes"):
        pdf = _pdf_text(export_pdf(session, segments, summary, [], "pt", parts=parts, advisor=comments))
        assert heading in pdf and "Quem paga o frete da amostra?" in pdf
        word = _docx_text(export_docx(session, segments, summary, [], "pt", parts=parts, advisor=comments))
        assert heading in word and TEXT_A in word
    assert heading not in _pdf_text(export_pdf(session, segments, summary, [], "pt", parts="transcript", advisor=comments))
    assert heading not in _docx_text(export_docx(session, segments, summary, [], "pt", parts="transcript", advisor=comments))
    assert heading not in _pdf_text(export_pdf(session, segments, summary, [], "pt"))
    assert heading not in _docx_text(export_docx(session, segments, summary, [], "pt"))
    # Sem ata, a seção sai igual.
    bare = _docx_text(export_docx(session, segments, None, [], "pt", parts="notes", advisor=comments))
    assert heading in bare and TEXT_B in bare


def test_docx_notes_leaves_transcript_out() -> None:
    from app.domain.models import Session, TranscriptSegment

    now = datetime.now(tz=UTC)
    session = Session(id="s", title="T", started_at=now, ended_at=now, status="stopped")
    segments = [TranscriptSegment(id="g", session_id="s", start_ms=0, end_ms=1000, text="fala da transcrição")]
    summary = Summary(id="x", session_id="s", highlights=[], decisions=[], action_items=[], raw_text="",
                      notes_markdown="## Ata\n- ponto", created_at=now)
    assert "fala da transcrição" not in _docx_text(export_docx(session, segments, summary, [], "pt", parts="notes"))


async def test_c30_json_export(client: AsyncClient, app) -> None:
    store = app.state.container.store
    _previous, current = await _series(store)
    await store.add_advisor_comment(_comment(current.id, 1000, TEXT_A, "question:a"))
    body = (await client.get(f"/sessions/{current.id}/export", headers=auth(), params={"format": "json"})).json()
    assert [c["text"] for c in body["advisor_comments"]] == [TEXT_A]


async def test_c31_no_advisor_text_in_other_prompts(tmp_path) -> None:
    mark = "ZZ-ADVISOR-MARK"
    store = await _store(tmp_path)
    previous, current = await _series(store)
    await _speech(store, current.id, [(1_000, "A tabela de clientes ficou pronta ontem.")])
    for session in (previous, current):
        await store.add_advisor_comment(_comment(session.id, 1000, f"Comentário {mark}", "question:m"))
    memory = MemoryService(_RecordingLlm(MEMORY_JSON), store, BriefService(store))
    chat_llm, sum_llm = _RecordingLlm(), _RecordingLlm()
    await ChatService(chat_llm, store, memory=memory).ask("O que ficou combinado?", session_id=current.id)
    await SummarizeService(sum_llm, store, TaskService(store), memory=memory).summarize(current.id)
    await memory.compare(current.id)
    prompts = chat_llm.prompts + sum_llm.prompts + memory._llm.prompts
    assert prompts and not any(mark in prompt for prompt in prompts)
    assert mark not in (await store.get_summary(current.id)).notes_markdown
