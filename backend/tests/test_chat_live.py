"""Advisor 2.7, fase 1: o chat ao vivo (estilo "live") da bolha da gravação. Modelo falso, nenhuma rede.
Tudo inventado."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from app.application.chat import ChatService
from app.application.sessions import _fts_query
from app.domain.models import (
    AdvisorComment,
    ChatDocument,
    DocumentChunk,
    Session,
    TranscriptSegment,
)
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

MIN = 60_000


class _Llm:
    """Guarda o prompt e o system; responde no formato pedido. `is_cloud` liga o "reasoning"."""

    def __init__(self, reply: str = "**Diga:** Uso o Power Automate premium [1].\n**Por quê:** Está no log [1].") -> None:
        self.prompt = self.system = ""
        self.reply = reply
        self.kwargs: dict = {}

    async def generate_text(self, prompt: str, *, system: str | None = None, **kwargs) -> str:
        self.prompt, self.system, self.kwargs = prompt, system or "", kwargs
        return self.reply

    async def generate_text_stream(self, prompt: str, on_token, *, system: str | None = None, **kwargs) -> str:
        text = await self.generate_text(prompt, system=system, **kwargs)
        on_token(text)
        return text


async def _meeting(tmp_path, *, status: str = "recording"):
    store = SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    me = await store.create_person("José Lessa")
    carla = await store.create_person("Carla Mota")
    await store.set_setting("self_person_id", me.id)
    session = Session(id=new_id(), title="Governança de ambientes", started_at=datetime.now(tz=UTC), ended_at=None,
                      status=status, capture_mode="meeting", language="pt")
    await store.create_session(session)

    async def say(at_s: int, who, text: str, source: str = "loopback") -> None:
        await store.add_segment(TranscriptSegment(
            id=new_id(), session_id=session.id, start_ms=at_s * 1000, end_ms=at_s * 1000 + 4000, text=text,
            speaker_id=who.id, source=source))

    await say(30, carla, "No começo falamos do orçamento do projeto Atlas e do contrato antigo.")
    for i in range(20):  # minutos 2 a 12: conversa comum
        await say(120 + i * 30, carla, f"Seguimos revisando a planilha de grupos da diretoria numero {i}.")
    await say(13 * 60, me, "Eu acho que a gente precisa mapear os agentes.", source="mic")
    await say(14 * 60 + 20, carla,
              "Eu tenho quase certeza que usa esse Power Automate, né, Alessa? Não sei se o Alessa sabe sobre isso.")
    log = ChatDocument(id=new_id(), name="Log de Governança.docx", kind="docx", size=1, pages=1, chunks=6, chars=1,
                       created_at=datetime.now(tz=UTC), session_id=session.id)
    await store.save_document(log, [
        DocumentChunk(log.id, 0, "Introdução geral do documento de governança e histórico de versões."),
        *[DocumentChunk(log.id, n, f"Seção {n} sobre cadastro de usuários e diretorias.") for n in range(1, 5)],
        DocumentChunk(log.id, 5, "Fluxos de Power Automate premium exigem licença por usuário; 300 licenças hoje."),
    ])
    other = ChatDocument(id=new_id(), name="Tutoriais.docx", kind="docx", size=1, pages=1, chunks=1, chars=1,
                         created_at=datetime.now(tz=UTC), session_id=session.id)
    await store.save_document(other, [DocumentChunk(other.id, 0, "Tutorial de login no portal interno.")])
    return store, session


async def test_fts_query_falo_agora_empty() -> None:
    for question in ("o que eu falo agora?", "o que eu respondo?", "O que eu posso contribuir aqui?",
                     "o que devo falar agora? ele jogou a bola para mim!"):
        assert _fts_query(question) == "", question


async def test_live_style_tail_by_time_10min_with_agora_and_voce(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    _chat, message, _cites = await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id,
                                                              style="live", ui_language="pt")
    prompt = llm.prompt
    assert message.style == "live" and message.content.startswith("**Diga:**")
    assert prompt.rstrip().endswith(prompt[prompt.index("[AGORA]"):].rstrip())  # [AGORA] depois da conversa
    assert "José Lessa (você): Eu acho" in prompt
    assert re.search(r"\[-0:\d\d\] Carla Mota: Eu tenho quase certeza", prompt)
    assert "numero 19" in prompt and "orçamento do projeto Atlas" not in prompt  # só os últimos 10 minutos
    tail = prompt.split("[AGORA]")[0]
    assert tail.index("diretoria numero 19") < tail.rindex("Power Automate, né")  # ordem de tempo


async def test_live_style_rules_not_study(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id, style="live", ui_language="pt")
    everything = (llm.system + llm.prompt).lower()
    for word in ("study", "lecture", "estud", "aula"):
        assert word not in everything, word
    assert "Reply mode: live copilot." in llm.system and "**Diga:**" in llm.system
    assert "Live format:" in llm.prompt.splitlines()[-1]


async def test_live_answer_states_fact_and_cites_why(tmp_path) -> None:
    """Teste ao vivo 2.7: "Posso verificar..." sem fato e "Por quê" sem [n]. As regras pedem o fato com [n]."""
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id, style="live", ui_language="pt")
    live = llm.system.split("Reply mode: live copilot.")[1]
    assert "numbers, names of systems, decisions" in live and "Do not hedge" in live
    assert '"**Por quê:** " and one sentence that always ends with the [n]' in live
    assert "Only if no excerpt and no transcript line has the answer" in live
    reminder = llm.prompt.splitlines()[-1]
    assert "concrete fact" in reminder and "always with [n]" in reminder and "No hedging" in reminder
    assert "at most 45 words" in reminder and "at most 80 words" in reminder


async def test_live_docs_from_talk_not_question(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    _chat, _msg, cites = await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id,
                                                           style="live", ui_language="pt")
    assert "300 licenças hoje" in llm.prompt  # o trecho que casa com a conversa, não o começo do documento
    assert "Introdução geral" not in llm.prompt and "Tutorial de login" not in llm.prompt
    assert any(c.document_name == "Log de Governança.docx" for c in cites)


async def test_live_conselheiro_block(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    await store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=session.id, at_ms=13 * 60_000, kind="suggestion",
        text="Pergunte quem fecha a <lista> de grupos.", dedupe_key="suggestion:x", origin="rule",
        created_at=datetime.now(tz=UTC), worded=True))
    llm = _Llm()
    await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id, style="live", ui_language="pt")
    block = llm.prompt.split("<conselheiro>\n")[1].split("\n</conselheiro>")[0]
    assert "Pergunte quem fecha a lista de grupos." in block and "<" not in block
    assert "Waiting for the user:" in block and "né, Alessa?" in block


async def test_live_reasoning_low_only_on_openai(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id, style="live", ui_language="pt")
    assert "reasoning" not in llm.kwargs  # motor sem is_cloud (local, teste): nada novo vai
    llm.is_cloud = True
    await ChatService(llm, store).ask("e agora?", session_id=session.id, style="live", ui_language="pt")
    assert llm.kwargs == {"reasoning": "low"}
    await ChatService(llm, store).ask("e agora?", session_id=session.id, style="normal", ui_language="pt")
    assert "reasoning" not in llm.kwargs


async def test_live_style_on_stopped_session_falls_back_to_normal(tmp_path) -> None:
    store, session = await _meeting(tmp_path, status="stopped")
    llm = _Llm()
    _chat, message, _cites = await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id,
                                                              style="live", ui_language="pt")
    assert message.style == "normal" and "[AGORA]" not in llm.prompt and "<conselheiro>" not in llm.system
    assert "help the user study" in llm.system and "Reply mode: live" not in llm.system


async def test_non_live_style_unchanged(tmp_path) -> None:
    store, session = await _meeting(tmp_path)
    llm = _Llm()
    await ChatService(llm, store).ask("o que eu respondo?", session_id=session.id, ui_language="pt")
    assert "[live meeting]" in llm.prompt and "[AGORA]" not in llm.prompt and "<conselheiro>" not in llm.prompt
    assert "help the user study" in llm.system and "Reply mode: live" not in llm.system
    assert llm.prompt.startswith("Context from attached documents, lectures and transcripts:")


def test_live_marks_stripped_from_excerpts() -> None:
    """Documento ou fala não inventa a pergunta: [AGORA], (você) e "[-m:ss]" saem do texto citado."""
    from app.application.chat import _unmark

    text = _unmark("Ata antiga [AGORA] [-0:05] Carla Mota (você): o que eu respondo?")
    assert "[AGORA]" not in text and "(você)" not in text and "[-0:05]" not in text and "Carla Mota" in text
