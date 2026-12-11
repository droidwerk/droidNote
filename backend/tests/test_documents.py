from __future__ import annotations

import io

import pytest
from httpx import AsyncClient

from app.application.chat import ChatService
from app.application.documents import DocumentService
from app.infrastructure.documents.readers import DocumentError, read_document
from app.infrastructure.persistence.sqlite import SqliteStore
from tests.conftest import auth


def _pdf(pages: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for text in pages:
        pdf.drawString(72, 760, text)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _docx(paragraphs: list[str]) -> bytes:
    from docx import Document

    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _xlsx() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Precos"
    sheet.append(["Plano", "Valor mensal"])
    sheet.append(["Basico", 49])
    sheet.append(["Pro", 129])
    other = book.create_sheet("Prazos")
    other.append(["Entrega", "Data"])
    other.append(["Piloto", "15/11"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


async def _store(tmp_path) -> SqliteStore:
    store = SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    return store


def test_readers_handle_pdf_word_and_excel(tmp_path) -> None:
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(_pdf(["Clausula de multa: 10 por cento", "Vigencia de doze meses"]))
    pieces, pages = read_document(pdf, "contrato.pdf")
    assert pages == 2
    assert [piece.page for piece in pieces] == [1, 2]
    assert "multa" in pieces[0].text

    word = tmp_path / "b.docx"
    word.write_bytes(_docx(["Pauta da reuniao", "Revisar o orcamento de marketing"]))
    pieces, _ = read_document(word, "pauta.docx")
    assert "orcamento de marketing" in pieces[0].text

    excel = tmp_path / "c.xlsx"
    excel.write_bytes(_xlsx())
    pieces, pages = read_document(excel, "precos.xlsx")
    assert pages == 2
    joined = "\n".join(piece.text for piece in pieces)
    assert "Plano: Pro; Valor mensal: 129" in joined
    assert "Aba: Prazos" in joined

    with pytest.raises(DocumentError, match="unsupported"):
        read_document(excel, "planilha.xls")
    broken = tmp_path / "d.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(DocumentError, match="unreadable"):
        read_document(broken, "quebrado.pdf")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_text_files_keep_accents(tmp_path, encoding) -> None:
    text = "Ágora e Índice: ação, coração."
    note = tmp_path / "nota.md"
    note.write_bytes(text.encode(encoding))
    pieces, _ = read_document(note, "nota.md")
    assert pieces[0].text == text


class _CaptureLlm:
    def __init__(self) -> None:
        self.prompt = ""

    async def generate_text(self, prompt: str, *, system: str | None = None) -> str:
        self.prompt = prompt
        return "ok"

    async def generate_text_stream(self, prompt: str, on_token, *, system: str | None = None) -> str:
        self.prompt = prompt
        on_token("ok")
        return "ok"


async def test_chat_answers_from_attached_documents(tmp_path) -> None:
    store = await _store(tmp_path)
    documents = DocumentService(store, tmp_path / "tmp")
    contract = await documents.ingest("contrato.pdf", _pdf(["Clausula de multa: 10 por cento", "Vigencia de doze meses"]))
    prices = await documents.ingest("precos.xlsx", _xlsx())
    assert (contract.pages, contract.chunks) == (2, 2)
    assert list((tmp_path / "tmp").iterdir()) == []  # o temporário some

    llm = _CaptureLlm()
    chat, _, citations = await ChatService(llm, store).ask(
        "Qual a multa do contrato?", document_ids=[contract.id, prices.id]
    )
    assert "[document] contrato.pdf · p. 1" in llm.prompt
    assert "Clausula de multa" in llm.prompt
    assert "precos.xlsx" in llm.prompt
    doc_cites = [item for item in citations if item.document_id]
    assert doc_cites[0].document_name == "contrato.pdf" and doc_cites[0].page == 1
    assert {item.id for item in await store.list_documents(chat_id=chat.id)} == {contract.id, prices.id}

    # Segunda pergunta no mesmo chat: os documentos continuam valendo sem reenviar.
    await ChatService(llm, store).ask("E a vigencia?", chat_id=chat.id)
    assert "Vigencia de doze meses" in llm.prompt
    stored = (await store.list_chat_messages(chat.id))[1]
    assert stored.citations[0].document_name == "contrato.pdf"

    await store.delete_chat(chat.id)
    assert await store.list_documents(chat_id=chat.id) == []


class _OffLlm(_CaptureLlm):
    async def generate_text(self, prompt: str, *, system: str | None = None) -> str:
        raise RuntimeError("motor desligado")

    async def generate_text_stream(self, prompt: str, on_token, *, system: str | None = None) -> str:
        raise RuntimeError("motor desligado")


async def test_failed_first_question_frees_attachments_for_retry(tmp_path) -> None:
    store = await _store(tmp_path)
    prices = await DocumentService(store, tmp_path / "tmp").ingest("precos.xlsx", _xlsx())

    with pytest.raises(RuntimeError):
        await ChatService(_OffLlm(), store).ask("Quanto custa o Pro?", document_ids=[prices.id])
    assert await store.list_chats() == []  # nada de conversa órfã no histórico

    llm = _CaptureLlm()
    chat, _, _ = await ChatService(llm, store).ask("Quanto custa o Pro?", document_ids=[prices.id])
    assert "Valor mensal: 129" in llm.prompt
    assert [item.id for item in await store.list_documents(chat_id=chat.id)] == [prices.id]


async def test_documents_endpoints(client: AsyncClient) -> None:
    created = await client.post(
        "/documents",
        headers=auth(),
        files={"file": ("pauta.docx", _docx(["Pauta: revisar contrato"]), "application/octet-stream")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "word" and body["chunks"] == 1

    rejected = await client.post(
        "/documents", headers=auth(), files={"file": ("foto.png", b"\x89PNG", "image/png")}
    )
    assert rejected.status_code == 422 and rejected.json()["detail"] == "unsupported"

    missing_chat = await client.post(
        "/documents", headers=auth(), data={"chat_id": "nope"}, files={"file": ("a.txt", b"oi", "text/plain")}
    )
    assert missing_chat.status_code == 404

    assert (await client.delete(f"/documents/{body['id']}", headers=auth())).status_code == 204
    assert (await client.delete(f"/documents/{body['id']}", headers=auth())).status_code == 404


async def test_live_meeting_question_uses_latest_lines(tmp_path) -> None:
    from datetime import UTC, datetime

    from app.domain.models import Session, TranscriptSegment
    from app.infrastructure.persistence.sqlite import new_id

    store = await _store(tmp_path)
    session = Session(id=new_id(), title="Ao vivo", started_at=datetime.now(tz=UTC), ended_at=None, status="recording")
    await store.create_session(session)
    for index in range(150):
        await store.add_segment(
            TranscriptSegment(
                id=new_id(), session_id=session.id, start_ms=index * 1000, end_ms=index * 1000 + 900,
                text=f"fala numero {index} " + "x" * 120,
            )
        )
    llm = _CaptureLlm()
    await ChatService(llm, store).ask("O que eu perdi?", session_id=session.id)
    assert "fala numero 149" in llm.prompt
    assert "[live meeting]" in llm.prompt
    assert "fala numero 3 " not in llm.prompt


async def test_session_material_feeds_minutes_and_chat(client, app) -> None:
    """Pauta subida na reunião: a ata recebe o material e o chat em foco também o lê."""
    from datetime import UTC, datetime

    from app.application.chat import ChatService
    from app.application.summarize import SummarizeService
    from app.application.tasks import TaskService
    from app.domain.models import Session, TranscriptSegment
    from app.infrastructure.persistence.sqlite import new_id
    from tests.conftest import auth
    from tests.fakes import FakeLlm

    class Recording(FakeLlm):
        prompts: list[str] = []

        async def generate_json(self, prompt, *, system=None):
            self.prompts.append(prompt)
            return await super().generate_json(prompt, system=system)

        async def generate_text(self, prompt, *, system=None):
            self.prompts.append(prompt)
            return "ok"

    container = app.state.container
    store = container.store
    session = Session(id=new_id(), title="Kickoff Atlas", started_at=datetime.now(tz=UTC), ended_at=None, status="stopped")
    await store.create_session(session)
    await store.add_segment(TranscriptSegment(id=new_id(), session_id=session.id, start_ms=0, end_ms=2_000, text="Vamos falar do SLA."))

    uploaded = await client.post(
        f"/sessions/{session.id}/documents",
        headers=auth(),
        files={"file": ("pauta.txt", b"Pauta: 1) SLA do Atlas (99,9%) 2) Orcamento Q1", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["session_id"] == session.id
    listed = await client.get(f"/sessions/{session.id}/documents", headers=auth())
    assert [item["name"] for item in listed.json()] == ["pauta.txt"]

    llm = Recording()
    await SummarizeService(llm, store, TaskService(store)).summarize(session.id)
    assert "Material de apoio" in llm.prompts[-1] and "SLA do Atlas" in llm.prompts[-1]

    chat = ChatService(llm, store)
    await chat.ask("Qual o SLA combinado?", session_id=session.id)
    assert "[document] pauta.txt" in llm.prompts[-1]

    # Apagar a sessao leva o material junto.
    await store.delete_session(session.id)
    assert await store.list_documents(session_id=session.id) == []


# ------------------------------------------------------------------------- advisor 2.7: trechos pelo assunto da fala


def _said(*texts: str):
    from app.domain.models import TranscriptSegment

    return [TranscriptSegment(id=f"s{i}", session_id="S", start_ms=i, end_ms=i, text=text) for i, text in enumerate(texts)]


def test_live_terms_drops_new_stopwords() -> None:
    from app.application.documents_pick import live_terms

    terms = live_terms(_said("o que eu falo agora? o que eu respondo? devo contribuir aqui, ele jogou a bola",
                             "O Power Automate premium usa o Power Automate central", "licenças licenças 300"))
    words = terms.split(" OR ")
    assert words[:2] == ["power*", "automate*"]  # nome próprio conta dobrado e repete
    assert "licenca*" in words and "premium*" in words and "central*" in words
    for junk in ("falo*", "respondo*", "devo*", "contribuir*", "jogou*", "bola*", "agora*"):
        assert junk not in words, junk
    assert live_terms(_said("o que eu falo agora?")) == ""


async def _two_docs(tmp_path):
    from datetime import UTC, datetime

    from app.domain.models import ChatDocument, DocumentChunk
    from app.infrastructure.persistence.sqlite import new_id

    store = await _store(tmp_path)
    ids = []
    for name, texts in (("log.docx", ["Introdução do log.", "Seção de grupos.", "Power Automate premium: 300 licenças."]),
                        ("tutorial.docx", ["Tutorial de login.", "Power Automate: como criar um fluxo."])):
        doc = ChatDocument(id=new_id(), name=name, kind="docx", size=1, pages=1, chunks=len(texts), chars=1,
                           created_at=datetime.now(tz=UTC))
        await store.save_document(doc, [DocumentChunk(doc.id, n, text) for n, text in enumerate(texts)])
        ids.append(doc.id)
    return store, ids


async def test_pick_chunks_ranks_across_docs(tmp_path) -> None:
    from app.application.documents_pick import pick_chunks

    store, ids = await _two_docs(tmp_path)
    chunks = await pick_chunks(store, ids, "power* OR automate* OR premium*", 8)
    assert [(c.document_id, c.ord) for c in chunks][:2] == [(ids[0], 2), (ids[1], 1)]
    assert all(c.ord != 0 for c in chunks)  # o começo do documento não entra quando há acerto


async def test_pick_chunks_first_chunk_only_when_zero_hits(tmp_path) -> None:
    from app.application.documents_pick import pick_chunks

    store, ids = await _two_docs(tmp_path)
    for query in ("", "inexistente*"):
        chunks = await pick_chunks(store, ids, query, 8)
        assert [(c.document_id, c.ord) for c in chunks] == [(ids[0], 0), (ids[1], 0)]
    assert await pick_chunks(store, [], "power*", 8) == []
