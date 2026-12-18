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
from app.domain.models import AdvisorComment, Session, Summary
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


# ================================================================ S4: C57 (comentário que cita outra reunião)

RECALL_MARK = "ZZ-RECALL-MARK entrega da proposta"
TITLE_A = "ZZ-TITLE-A"
NOTES_A = f"- {RECALL_MARK}\n"


async def _recall_in(store, b_id: str) -> tuple[Session, AdvisorComment]:
    started = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)
    a = Session(id=new_id(), title=TITLE_A, started_at=started, ended_at=started, status="stopped")
    await store.create_session(a)
    await store.save_summary(Summary(id=new_id(), session_id=a.id, highlights=[], decisions=[], action_items=[],
                                     raw_text="", created_at=started, notes_markdown=NOTES_A))
    comment = AdvisorComment(
        id=new_id(), session_id=b_id, at_ms=5_000, kind="recall", text=f"Da ata de outra reunião: “{RECALL_MARK}”",
        dedupe_key="question:r", origin="rule", created_at=datetime.now(tz=UTC), source_kind="minutes",
        source_session_id=a.id, quote=RECALL_MARK,
    )
    assert await store.add_advisor_comment(comment, source_text=NOTES_A)
    return a, comment


def _clean(text: str) -> bool:
    return RECALL_MARK not in text and TITLE_A not in text and "03/11/2026" not in text and "2026-11-03" not in text


async def test_c57_never_exported(tmp_path) -> None:
    store, current = await _with_comments(tmp_path)
    await _recall_in(store, current.id)
    service = SessionService(store)
    session = await store.get_session(current.id)
    segments = await store.list_segments(current.id)
    summary = await store.get_summary(current.id)
    comments = await store.list_advisor_comments(current.id)
    assert {c.kind for c in comments} == {"question", "recall"}
    for parts in ("all", "notes"):
        md = await service.export_markdown(current.id, "pt", parts=parts)
        pdf = _pdf_text(export_pdf(session, segments, summary, [], "pt", parts=parts, advisor=comments))
        word = _docx_text(export_docx(session, segments, summary, [], "pt", parts=parts, advisor=comments))
        assert TEXT_A in md and TEXT_A in word and "Quem paga o frete da amostra?" in pdf
        assert _clean(md) and _clean(pdf) and _clean(word)


async def test_c57_json_detail_and_hello(client: AsyncClient, app) -> None:
    from app.api.v1.endpoints.ws import hello_payload

    container = app.state.container
    store = container.store
    _previous, current = await _series(store)
    await store.add_advisor_comment(_comment(current.id, 1000, TEXT_A, "question:a"))
    a, _ = await _recall_in(store, current.id)
    for parts in ("all", "notes"):
        body = (await client.get(f"/sessions/{current.id}/export", headers=auth(),
                                 params={"format": "json", "parts": parts})).json()
        assert [c["text"] for c in body["advisor_comments"]] == [TEXT_A]
        assert _clean(str(body["advisor_comments"]))
        assert "relevant" not in body["advisor_comments"][0]
    detail = (await client.get(f"/sessions/{current.id}", headers=auth())).json()
    assert all(c["relevant"] is None for c in detail["advisor_comments"])
    [recall] = [c for c in detail["advisor_comments"] if c["kind"] == "recall"]
    assert recall["source"]["kind"] == "minutes" and recall["source"]["session_id"] == a.id
    assert recall["source"]["title"] == TITLE_A and recall["source"]["started_at"].startswith("2026-11-03")
    assert "quote" not in recall and "dedupe_key" not in recall

    state = container.capture.state
    await store.set_setting("advisor_mode", "quiet")
    state.recording, state.session_id = True, current.id
    try:
        hello = (await hello_payload(container))["advisor"]["comments"]
        assert [c["source"]["title"] for c in hello if c["kind"] == "recall"] == [TITLE_A]
        assert all("relevant" in c for c in hello)
        await store.set_session_deleted(a.id, datetime.now(tz=UTC))
        assert all(c["kind"] != "recall" for c in (await hello_payload(container))["advisor"]["comments"])
    finally:
        state.recording, state.session_id = False, None
    detail = (await client.get(f"/sessions/{current.id}", headers=auth())).json()
    assert [c["kind"] for c in detail["advisor_comments"]] == ["question"]


async def test_partner_kinds_meeting_source_never_exported_document_source_is(client: AsyncClient, app) -> None:
    """`remind` que cita outra reunião fica fora de toda exportação; `answer` que cita um documento desta mesma
    gravação sai (com o texto, sem o trecho copiado)."""
    from app.domain.models import ChatDocument, DocumentChunk

    store = app.state.container.store
    _previous, current = await _series(store)
    _a, cited = await _recall_in(store, current.id)
    remind = AdvisorComment(**{**cited.__dict__, "id": new_id(), "kind": "remind", "dedupe_key": "remind:s1",
                               "text": f"Ficou decidido: {RECALL_MARK}"})
    assert await store.add_advisor_comment(remind, source_text=NOTES_A)
    doc = ChatDocument(id=new_id(), name="Contrato ZZ.pdf", kind="pdf", size=1, pages=1, chunks=1, chars=1,
                       created_at=datetime.now(tz=UTC), session_id=current.id)
    await store.save_document(doc, [DocumentChunk(doc.id, 0, "O prazo de entrega é 20/01. ZZ-DOC-QUOTE")])
    answer_text = "O contrato fixa a entrega em 20/01."
    assert await store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=current.id, at_ms=9_000, kind="answer", text=answer_text, dedupe_key="answer:s2",
        origin="rule", created_at=datetime.now(tz=UTC), worded=True, source_kind="document",
        source_session_id=current.id, source_id=doc.id, quote="O prazo de entrega é 20/01. ZZ-DOC-QUOTE"))

    session = await store.get_session(current.id)
    segments = await store.list_segments(current.id)
    comments = await store.list_advisor_comments(current.id)
    assert [c.kind for c in comments] == ["recall", "remind", "answer"]
    for parts in ("all", "notes"):
        md = await SessionService(store).export_markdown(current.id, "pt", parts=parts)
        pdf = _pdf_text(export_pdf(session, segments, None, [], "pt", parts=parts, advisor=comments))
        word = _docx_text(export_docx(session, segments, None, [], "pt", parts=parts, advisor=comments))
        body = (await client.get(f"/sessions/{current.id}/export", headers=auth(),
                                 params={"format": "json", "parts": parts})).json()
        assert [c["kind"] for c in body["advisor_comments"]] == ["answer"]
        assert body["advisor_comments"][0]["source"]["title"] == "Contrato ZZ.pdf"
        for text in (md, pdf, word):
            assert answer_text in text and "ZZ-DOC-QUOTE" not in text
        assert _clean(md) and _clean(pdf) and _clean(word) and _clean(str(body))


async def test_c57_route_segment_edit_drops_quote(client: AsyncClient, app) -> None:
    from app.domain.models import TranscriptSegment

    store = app.state.container.store
    _previous, b = await _series(store)
    a = Session(id=new_id(), title="A", started_at=datetime.now(tz=UTC), ended_at=None, status="stopped")
    await store.create_session(a)
    spoken = "A entrega da proposta ao cliente ficou para o dia 15 ZZ-SPOKEN"
    seg = TranscriptSegment(id=new_id(), session_id=a.id, start_ms=0, end_ms=4000, text=spoken)
    await store.add_segment(seg)
    await store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=b.id, at_ms=1, kind="recall", text=f"Dito em outra reunião: “{spoken}”",
        dedupe_key="question:z", origin="rule", created_at=datetime.now(tz=UTC), source_kind="segment",
        source_session_id=a.id, source_id=seg.id, source_ms=0, quote=spoken), source_text=spoken)
    assert len((await client.get(f"/sessions/{b.id}", headers=auth())).json()["advisor_comments"]) == 1
    response = await client.patch(f"/sessions/{a.id}/segments/{seg.id}", headers=auth(), json={"text": "outra fala"})
    assert response.status_code == 200
    assert (await client.get(f"/sessions/{b.id}", headers=auth())).json()["advisor_comments"] == []
    markdown = (await client.get(f"/sessions/{b.id}/export", headers=auth(), params={"format": "markdown"})).text
    assert "ZZ-SPOKEN" not in markdown


async def test_c57_c31_recall_mark_not_in_prompts(tmp_path) -> None:
    store = await _store(tmp_path)
    _previous, current = await _series(store)
    await _speech(store, current.id, [(1_000, "A tabela de clientes ficou pronta ontem.")])
    await _recall_in(store, current.id)
    memory = MemoryService(_RecordingLlm(MEMORY_JSON), store, BriefService(store))
    chat_llm, sum_llm = _RecordingLlm(), _RecordingLlm()
    await ChatService(chat_llm, store, memory=memory).ask("O que ficou combinado?", session_id=current.id)
    await SummarizeService(sum_llm, store, TaskService(store), memory=memory).summarize(current.id)
    await memory.compare(current.id)
    prompts = chat_llm.prompts + sum_llm.prompts + memory._llm.prompts
    assert prompts and not any("ZZ-RECALL-MARK" in prompt for prompt in prompts)
    assert "ZZ-RECALL-MARK" not in (await store.get_summary(current.id)).notes_markdown


# ------------------------------------------------------------------------- C57 (fonte da web, S5)

WEB_TEXT = "O limite é de dez pastas no plano gratuito."
WEB_URL = "https://learn.example.com/a"


async def test_c57_web_source_is_plain_text(tmp_path) -> None:
    store, current = await _with_comments(tmp_path)
    web = AdvisorComment(id=new_id(), session_id=current.id, at_ms=45 * 60_000, kind="outside", text=WEB_TEXT,
                         dedupe_key="question:w", origin="rule", created_at=datetime.now(tz=UTC),
                         source_kind="web", source_url=WEB_URL)
    assert await store.add_advisor_comment(web)
    line = f"- [45:00] {WEB_TEXT} (Fonte: {WEB_URL})"
    assert line in await SessionService(store).export_markdown(current.id, "pt", parts="notes")
    session = await store.get_session(current.id)
    segments = await store.list_segments(current.id)
    summary = await store.get_summary(current.id)
    comments = await store.list_advisor_comments(current.id)
    word = export_docx(session, segments, summary, [], "pt", parts="notes", advisor=comments)
    assert f"{WEB_TEXT} (Fonte: {WEB_URL})" in _docx_text(word)
    assert not any("hyperlink" in rel.reltype for rel in docx.Document(io.BytesIO(word)).part.rels.values())
    pdf = export_pdf(session, segments, summary, [], "pt", parts="notes", advisor=comments)
    assert "learn.example.com/a" in _pdf_text(pdf)
    for page in pypdf.PdfReader(io.BytesIO(pdf)).pages:
        assert not [a for a in (page.get("/Annots") or []) if a.get_object().get("/Subtype") == "/Link"]


# ================================================================ advisor 2.6.1 B5 (backend.md B-31, B-32, B-42)


async def _voted(store, session_id: str) -> dict[str, AdvisorComment]:
    out = {}
    for i, (mark, value) in enumerate((("ZZ-NO", False), ("ZZ-YES", True), ("ZZ-OPEN", None))):
        comment = _comment(session_id, (i + 1) * 60_000, f"Comentário {mark} da reunião.", f"question:{mark}")
        assert await store.add_advisor_comment(comment)
        if value is not None:
            assert await store.set_advisor_relevance(session_id, comment.id, value)
        out[mark] = comment
    return out


async def test_b5_no_vote_in_any_export(client: AsyncClient, app) -> None:
    """B-31: "Não" fica fora das quatro saídas; "Sim" e sem resposta saem sem marca nenhuma do voto."""
    store = app.state.container.store
    _previous, current = await _series(store)
    await _summary(store, current.id, decisions=["Migração adiada"], overview="Fizemos a tabela.")
    await _voted(store, current.id)
    url = f"/sessions/{current.id}/export"
    outputs = {}
    for fmt in ("markdown", "pdf", "docx", "json"):
        response = await client.get(url, headers=auth(), params={"format": fmt})
        assert response.status_code == 200, fmt
        outputs[fmt] = {"pdf": lambda r: _pdf_text(r.content), "docx": lambda r: _docx_text(r.content)}.get(
            fmt, lambda r: r.text)(response)
    for fmt, text in outputs.items():
        assert "ZZ-YES" in text and "ZZ-OPEN" in text and "ZZ-NO" not in text, fmt
        for line in text.replace(" - [", "\n- [").splitlines():
            if "ZZ-" in line:
                assert not any(word in line for word in ("Sim", "Não", "relevante")), (fmt, line)
    assert '"relevant"' not in outputs["json"]


async def test_b5_no_text_in_vote_logs(client: AsyncClient, app, caplog) -> None:
    """B-32: voto, desfazer e reset não põem texto nem citação no log."""
    import logging

    caplog.set_level(logging.DEBUG)
    store = app.state.container.store
    _previous, current = await _series(store)
    text, quote = "Comentário ZZ-LOG-TEXT da reunião.", "ZZ-LOG-QUOTE"
    comment = AdvisorComment(id=new_id(), session_id=current.id, at_ms=1000, kind="outside", text=text,
                             dedupe_key="outside:x", origin="rule", created_at=datetime.now(tz=UTC),
                             source_kind="web", source_url="https://e.example/a", quote=quote)
    assert await store.add_advisor_comment(comment)
    caplog.clear()  # o insert do próprio teste aparece no DEBUG do aiosqlite; daqui em diante só voto e reset
    url = f"/sessions/{current.id}/advisor/{comment.id}/relevant"
    for value in (False, None, True):
        assert (await client.put(url, headers=auth(), json={"relevant": value})).status_code == 200
    assert (await client.delete("/setup/advisor/feedback", headers=auth())).json() == {"cleared": 1}
    assert "advisor feedback cleared n=1" in caplog.text
    for record in caplog.records:
        message = record.getMessage() + (record.exc_text or "")
        assert "ZZ-LOG" not in message


FORBIDDEN = (
    # A-63, F-60 e B-42 juntas (build-order.md, decisão 6), comparadas em minúsculas.
    "anônim", "anonim", "anonym", "anónim", "não treina", "nao treina", "not train", "no entrena",
    "retenção", "retention", "retención", "30 dias", "30 days", "30 días", "conformidade", "conformidad",
    "complian", "cumplimiento",
)


def test_b5_no_forbidden_words() -> None:
    """B-42 (legal L-10): textos que esta parte põe em backend/app e a nota de build não usam as palavras proibidas.
    Arquivos sem o assunto antes do 2.6.1 são lidos inteiros; nos outros (que já falam de retenção de áudio),
    o código e as docstrings do 2.6.1 são lidos pelo inspect."""
    import inspect
    from pathlib import Path

    from app.api.v1.endpoints import capture, sessions as sessions_api, setup as setup_api, ws
    from app.application import export, setup
    from app.infrastructure.persistence.sqlite import PARTICIPANT_CHUNK, SqliteStore  # noqa: F401
    from app.schemas import api

    texts = {name: Path(module.__file__).read_text(encoding="utf-8")
             for name, module in (("export", export), ("sessions_api", sessions_api), ("capture", capture),
                                  ("ws", ws))}
    for name, obj in (
        ("store.set_advisor_relevance", SqliteStore.set_advisor_relevance),
        ("store.clear_advisor_feedback", SqliteStore.clear_advisor_feedback),
        ("store.list_advisor_feedback", SqliteStore.list_advisor_feedback),
        ("store.participant_ids_by_session", SqliteStore.participant_ids_by_session),
        ("setup.advisor_available", setup.advisor_available),
        ("setup_api.reset_advisor_feedback", setup_api.reset_advisor_feedback),
        ("setup_api.put_settings", setup_api.put_settings),
        ("api.AdvisorCommentOut", api.AdvisorCommentOut), ("api.AdvisorRelevantIn", api.AdvisorRelevantIn),
        ("api.AdvisorFeedbackResetOut", api.AdvisorFeedbackResetOut), ("api.AdvisorLastOut", api.AdvisorLastOut),
        ("api.AdvisorStatusOut", api.AdvisorStatusOut),
    ):
        texts[name] = inspect.getsource(obj)
    root = Path(__file__).resolve().parents[1]
    for path in (root / "app/domain/models.py", root / "app/infrastructure/persistence/sqlite.py",
                 root / "app/schemas/api.py"):
        # Linhas do 2.6.1 sem função própria (constantes, colunas, comentários).
        texts[path.name] = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                                     if any(key in line for key in ("ADVISOR_TEXT_MAX", "PARTICIPANT_CHUNK",
                                                                    "relevant", "suggestion", "advisor_available")))
    note = root.parent / "docs/backend/advisor-2.6.1.md"  # local (docs/backend/ fica fora do git)
    if note.exists():
        texts["build note"] = note.read_text(encoding="utf-8")
    hits = [(name, word) for name, text in texts.items() for word in FORBIDDEN if word in text.casefold()]
    assert hits == []
