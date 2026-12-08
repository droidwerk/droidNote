from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from app.api.v1.deps import AppContainer, get_container
from app.application.mindmap import MindMapService, to_markdown
from app.application.documents import MAX_BYTES, DocumentService
from app.application.advisor import comment_out
from app.application.export import export_docx, export_pdf, exportable
from app.application.memory import Memory, MemoryService
from app.application.search import search_extras
from app.application.speakers import UNSET
from app.core.config import session_recording_path
from app.core.logging import get_logger
from app.core.i18n import ui_message
from app.core.security import verify_token
from app.infrastructure.documents.readers import DocumentError
from app.domain.models import Session
from app.schemas.api import (
    DocumentOut,
    MemoryChangeOut,
    MemoryOut,
    MemoryResolvedOut,
    MemoryThreadOut,
    MindMapIn,
    MindMapOut,
    NoteHitOut,
    NoteUpdateIn,
    ParticipantsIn,
    PersonOut,
    SearchOut,
    SegmentOut,
    SegmentSpeakerIn,
    SessionBulkFailOut,
    SessionBulkIn,
    SessionBulkOut,
    SessionCountsOut,
    AdvisorCommentOut,
    AdvisorRelevantIn,
    SessionDetailOut,
    SessionOut,
    SessionTagsIn,
    SessionUpdateIn,
    SummaryHitOut,
    SummaryOut,
    TagOut,
    TaskHitOut,
    TaskOut,
    UserNoteIn,
    NoteExpandOut,
    UserNoteOut,
    UserNoteUpdateIn,
    VoiceAssignIn,
    VoiceOut,
    VoicesOut,
)

router = APIRouter(prefix="/sessions", tags=["sessions"], dependencies=[Depends(verify_token)])
log = get_logger("sessions.api")
_SAFE_NAME = re.compile(r"[^\w\s.-]+", re.UNICODE)


def _missing(request: Request | None = None) -> HTTPException:
    locale = "pt"
    if request is not None:
        locale = get_container(request.app).settings.ui_language
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ui_message(locale, "session_missing"))


def _download_name(title: str, session_id: str, suffix: str) -> str:
    cleaned = _SAFE_NAME.sub("", title).strip() or session_id
    return f"{cleaned[:80]}{suffix}"


def _audio_ids(container: AppContainer) -> set[str]:
    folder = container.settings.resolve_recordings_dir()
    if not folder.is_dir():
        return set()
    return {path.stem for path in folder.glob("*.wav") if path.is_file() and path.stat().st_size > 44}


async def _session_out(
    container: AppContainer,
    session: Session,
    *,
    tags: list | None = None,
    has_audio: bool | None = None,
) -> SessionOut:
    resolved_tags = tags if tags is not None else await container.store.list_session_tags(session.id)
    audio = _audio_ids(container) if has_audio is None else None
    exists = session.id in audio if audio is not None else bool(has_audio)
    return SessionOut.from_domain(session, tags=resolved_tags, has_audio=exists)


async def _named_segments(request: Request, segments) -> list[SegmentOut]:
    names = await get_container(request.app).speakers.name_map()
    return [SegmentOut.from_domain(item, names) for item in segments]


def _live_id(container: AppContainer) -> str | None:
    return container.capture.state.session_id if container.capture.is_recording() else None


@router.get("", response_model=list[SessionOut])
async def list_sessions(
    request: Request,
    tag_id: str | None = Query(default=None),
    scope: str = Query(default="active", pattern="^(active|archived|trash)$"),
) -> list[SessionOut]:
    container = get_container(request.app)
    sessions = await container.sessions.list_sessions(scope)
    tag_map = await container.store.tags_by_session_ids([item.id for item in sessions])
    audio = _audio_ids(container)
    if tag_id:
        sessions = [item for item in sessions if any(tag.id == tag_id for tag in tag_map.get(item.id, []))]
    return [
        SessionOut.from_domain(
            item,
            tags=tag_map.get(item.id, []),
            has_audio=item.id in audio,
        )
        for item in sessions
    ]


@router.get("/counts", response_model=SessionCountsOut)
async def session_counts(request: Request) -> SessionCountsOut:
    return SessionCountsOut(**await get_container(request.app).store.session_counts())


@router.post("/bulk", response_model=SessionBulkOut)
async def bulk_sessions(payload: SessionBulkIn, request: Request) -> SessionBulkOut:
    """Uma ação para várias conversas; cada id no seu próprio commit, falha de um não desfaz os outros."""
    container = get_container(request.app)
    live = _live_id(container)
    done: list[str] = []
    failed: list[SessionBulkFailOut] = []
    for session_id in dict.fromkeys(payload.ids):
        reason = await container.sessions.apply(
            session_id,
            payload.action,
            recording=session_recording_path(container.settings, session_id),
            live_id=live,
        )
        if reason:
            failed.append(SessionBulkFailOut(id=session_id, reason=reason))
        else:
            done.append(session_id)
    return SessionBulkOut(done=done, failed=failed)


@router.get("/search", response_model=SearchOut)
async def search_all(
    request: Request,
    q: str = Query(min_length=1),
) -> SearchOut:
    container = get_container(request.app)
    segments = await container.sessions.search(q)
    extras = await search_extras(container.store, q)
    # Notas, atas e tarefas de conversa na lixeira não aparecem; arquivadas continuam.
    kept = {item.id for item in await container.store.list_sessions()}

    def visible(session_id: str | None) -> bool:
        return session_id is None or session_id in kept

    return SearchOut(
        query=q,
        segments=await _named_segments(request, segments),
        notes=[NoteHitOut(**asdict(item)) for item in extras.notes if visible(item.session_id)],
        summaries=[SummaryHitOut(**asdict(item)) for item in extras.summaries if visible(item.session_id)],
        tasks=[TaskHitOut(**asdict(item)) for item in extras.tasks if visible(item.session_id)],
    )


@router.get("/{session_id}", response_model=SessionDetailOut)
async def get_session(
    session_id: str,
    request: Request,
    include: str | None = Query(default=None, pattern="^trash$"),
) -> SessionDetailOut:
    container = get_container(request.app)
    try:
        session = await container.sessions.get(session_id, include_trash=include == "trash")
    except KeyError:
        raise _missing(request) from None
    segments = await container.store.list_segments(session_id)
    summary = await container.store.get_summary(session_id)
    participants = await container.speakers.participants(session_id)
    names = await container.speakers.name_map()
    return SessionDetailOut(
        session=await _session_out(container, session),
        segments=[SegmentOut.from_domain(item, names) for item in segments],
        summary=SummaryOut.from_domain(summary) if summary else None,
        participants=[PersonOut.from_domain(item) for item in participants],
        advisor_comments=[
            AdvisorCommentOut(**comment_out(item)) for item in await container.store.list_advisor_comments(session_id)
        ],
    )


@router.patch("/{session_id}", response_model=SessionOut)
async def rename_session(session_id: str, payload: SessionUpdateIn, request: Request) -> SessionOut:
    container = get_container(request.app)
    try:
        session = await container.sessions.rename(session_id, payload.title)
    except KeyError:
        raise _missing(request) from None
    return await _session_out(container, session)


@router.put("/{session_id}/tags", response_model=list[TagOut])
async def set_session_tags(
    session_id: str,
    payload: SessionTagsIn,
    request: Request,
) -> list[TagOut]:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    tags = await container.store.set_session_tags(session_id, payload.tag_ids)
    return [TagOut.from_domain(item) for item in tags]


@router.put("/{session_id}/note", response_model=SummaryOut)
async def save_note(session_id: str, payload: NoteUpdateIn, request: Request) -> SummaryOut:
    try:
        summary = await get_container(request.app).sessions.save_note(
            session_id, payload.notes_markdown
        )
    except KeyError:
        raise _missing(request) from None
    return SummaryOut.from_domain(summary)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    request: Request,
    purge: bool = Query(default=False),
) -> None:
    """Sem `purge`: vai para a lixeira. `?purge=true`: apaga de vez, com o áudio, só o que já
    está na lixeira (409 not_trashed como no bulk): nenhum cliente pula a lixeira."""
    container = get_container(request.app)
    reason = await container.sessions.apply(
        session_id,
        "purge" if purge else "trash",
        recording=session_recording_path(container.settings, session_id),
        live_id=_live_id(container),
    )
    if reason == "missing":
        raise _missing(request)
    if reason:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)


@router.get("/{session_id}/search", response_model=SearchOut)
async def search_session(
    session_id: str,
    request: Request,
    q: str = Query(min_length=1),
) -> SearchOut:
    try:
        await get_container(request.app).sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    segments = await get_container(request.app).sessions.search(q, session_id=session_id)
    return SearchOut(query=q, segments=await _named_segments(request, segments))


@router.post("/{session_id}/summarize", response_model=SummaryOut)
async def summarize_session(
    session_id: str,
    request: Request,
    template_id: str | None = Query(default=None),
) -> SummaryOut:
    container = get_container(request.app)
    setup = await container.setup.status()
    if not setup.summarize_ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=setup.llm.message or ui_message(container.settings.ui_language, "llm_not_ready"),
        )
    try:
        summary = await container.summarize.summarize(session_id, template_id)
    except KeyError:
        raise _missing(request) from None
    await container.bus.publish({"type": "tasks", "session_id": session_id})
    return SummaryOut.from_domain(summary)


def _mindmaps(container: AppContainer) -> MindMapService:
    if container.mindmaps is None:
        container.mindmaps = MindMapService(container.store, container.llm, container.memory)
    return container.mindmaps


def _mindmap_out(record) -> MindMapOut:
    return MindMapOut(
        session_id=record.session_id,
        origin=record.origin,
        summary_id=record.summary_id,
        updated_at=record.updated_at,
        data=record.data,
        markdown=to_markdown(record.data),
    )


def _memory(container: AppContainer) -> MemoryService:
    if container.memory is None:
        container.memory = MemoryService(container.llm, container.store, container.brief)
    return container.memory


def _llm_failed(container: AppContainer, exc: Exception) -> HTTPException:
    """Motor caiu ou estourou o tempo: a tela recebe uma frase, não "Failed to fetch"."""
    log.warning("llm call failed: %s %s", type(exc).__name__, exc)
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=ui_message(container.settings.ui_language, "llm_failed"),
    )


async def _require_llm(container: AppContainer) -> None:
    setup = await container.setup.status()
    if not setup.summarize_ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=setup.llm.message or ui_message(container.settings.ui_language, "llm_not_ready"),
        )


def _documents(container: AppContainer) -> DocumentService:
    if container.documents is None:
        container.documents = DocumentService(container.store, container.settings.data_dir / "tmp")
    return container.documents


@router.get("/{session_id}/documents", response_model=list[DocumentOut])
async def list_session_documents(session_id: str, request: Request) -> list[DocumentOut]:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    return [DocumentOut.from_domain(item) for item in await _documents(container).list_for_session(session_id)]


@router.post("/{session_id}/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_session_document(session_id: str, request: Request, file: UploadFile = File(...)) -> DocumentOut:
    """Material de apoio da conversa (pauta, slides, contrato): a ata e o chat passam a usá-lo."""
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    data = await file.read(MAX_BYTES + 1)
    try:
        document = await _documents(container).ingest(file.filename or "", data, session_id=session_id)
    except DocumentError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return DocumentOut.from_domain(document)


@router.get("/{session_id}/mindmap", response_model=MindMapOut)
async def get_mindmap(session_id: str, request: Request) -> MindMapOut:
    """Mapa mental da conversa: o editado pela pessoa, ou um novo a partir da ata."""
    container = get_container(request.app)
    try:
        return _mindmap_out(await _mindmaps(container).get(session_id))
    except KeyError:
        raise _missing(request) from None


@router.put("/{session_id}/mindmap", response_model=MindMapOut)
async def save_mindmap(session_id: str, payload: MindMapIn, request: Request) -> MindMapOut:
    container = get_container(request.app)
    try:
        return _mindmap_out(await _mindmaps(container).save(session_id, payload.data))
    except KeyError:
        raise _missing(request) from None
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="nodeData") from None


@router.post("/{session_id}/mindmap/reset", response_model=MindMapOut)
async def reset_mindmap(session_id: str, request: Request) -> MindMapOut:
    """Descarta edições e monta o mapa de novo a partir da ata."""
    container = get_container(request.app)
    try:
        return _mindmap_out(await _mindmaps(container).reset(session_id))
    except KeyError:
        raise _missing(request) from None


@router.post("/{session_id}/mindmap/refine", response_model=MindMapOut)
async def refine_mindmap(session_id: str, request: Request) -> MindMapOut:
    """A IA reagrupa os ramos; folhas com momento ou tarefa são preservadas."""
    container = get_container(request.app)
    await _require_llm(container)
    try:
        return _mindmap_out(await _mindmaps(container).refine(session_id))
    except KeyError:
        raise _missing(request) from None
    except Exception as exc:
        raise _llm_failed(container, exc) from exc


def _memory_out(memory: Memory, titles: dict[str, Session]) -> MemoryOut:
    return MemoryOut(
        session_id=memory.session_id,
        mode=memory.mode,  # type: ignore[arg-type]
        generated=memory.generated,
        stale=memory.stale,
        language=memory.language,
        created_at=memory.created_at,
        thread=[
            MemoryThreadOut(
                session_id=item.session_id,
                title=item.title,
                started_at=item.started_at,
                reason=item.reason,  # type: ignore[arg-type]
                has_summary=item.has_summary,
                decisions=item.decisions,
                open_items=item.open_items,
            )
            for item in memory.thread
        ],
        resolved=[MemoryResolvedOut(item=item.item, how=item.how, task_id=item.task_id) for item in memory.resolved],
        still_open=memory.still_open,
        changed=[MemoryChangeOut(before=item.before, now=item.now) for item in memory.changed],
        new_items=memory.new_items,
        watch=memory.watch,
        pending=[TaskOut.from_domain(task, titles.get(task.session_id or "")) for task in memory.pending],
    )


async def _titles(container: AppContainer, memory: Memory) -> dict[str, Session]:
    wanted = {task.session_id for task in memory.pending if task.session_id}
    out: dict[str, Session] = {}
    for session_id in wanted:
        session = await container.store.get_session(session_id)
        if session is not None:
            out[session_id] = session
    return out


@router.get("/{session_id}/memory", response_model=MemoryOut)
async def get_memory(session_id: str, request: Request) -> MemoryOut:
    """Fio das reuniões anteriores e, se já comparada, o que mudou (sem chamar a IA)."""
    container = get_container(request.app)
    try:
        memory = await _memory(container).recall(session_id)
    except KeyError:
        raise _missing(request) from None
    return _memory_out(memory, await _titles(container, memory))


@router.post("/{session_id}/memory", response_model=MemoryOut)
async def compare_memory(
    session_id: str,
    request: Request,
    force: bool = Query(default=False),
) -> MemoryOut:
    """Compara a ata desta reunião com as anteriores da série (IA)."""
    container = get_container(request.app)
    await _require_llm(container)
    try:
        memory = await _memory(container).compare(session_id, force=force)
    except KeyError:
        raise _missing(request) from None
    except Exception as exc:
        raise _llm_failed(container, exc) from exc
    return _memory_out(memory, await _titles(container, memory))


@router.put("/{session_id}/participants", response_model=list[PersonOut])
async def set_participants(
    session_id: str,
    payload: ParticipantsIn,
    request: Request,
) -> list[PersonOut]:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    people = await container.speakers.set_participants(session_id, payload.person_ids)
    if container.capture.state.session_id == session_id:
        await container.capture.set_participants(session_id, payload.person_ids)
    return [PersonOut.from_domain(item) for item in people]


@router.patch("/{session_id}/segments/{segment_id}", response_model=SegmentOut)
async def patch_segment_speaker(
    session_id: str,
    segment_id: str,
    payload: SegmentSpeakerIn,
    request: Request,
) -> SegmentOut:
    container = get_container(request.app)
    speaker_id = payload.speaker_id if "speaker_id" in payload.model_fields_set else UNSET
    apply_forward = payload.apply_forward
    if speaker_id is UNSET and not payload.name:
        apply_forward = False
    voices = container.voices
    current = await container.store.get_segment(segment_id)
    speaker_change = speaker_id is not UNSET or bool(payload.name)
    clustered = bool(current is not None and current.speaker_cluster)
    by_voice = bool(speaker_change and clustered and voices is not None and payload.apply_forward)
    try:
        segment = await container.speakers.patch_segment(
            session_id,
            segment_id,
            speaker_id=speaker_id,
            name=payload.name,
            text=payload.text,
            apply_forward=apply_forward and not clustered,
            lock=speaker_change and not by_voice,
        )
        if by_voice and voices is not None and segment.speaker_cluster:
            # Nomear um trecho nomeia a voz inteira e ensina a impressão vocal.
            await voices.assign(session_id, segment.speaker_cluster, segment.speaker_id)
            refreshed = await container.store.get_segment(segment.id)
            segment = refreshed or segment
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ui_message(get_container(request.app).settings.ui_language, "segment_missing"),
        ) from None
    if container.capture.state.session_id == session_id:
        await container.capture.set_participants(
            session_id,
            [item.id for item in await container.speakers.participants(session_id)],
        )
        container.capture.note_speaker(segment.speaker_id, segment.source)
    names = await container.speakers.name_map()
    return SegmentOut.from_domain(segment, names)


@router.get("/{session_id}/notes", response_model=list[UserNoteOut])
async def list_user_notes(session_id: str, request: Request) -> list[UserNoteOut]:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    return [UserNoteOut.from_domain(item) for item in await container.store.list_user_notes(session_id)]


@router.post("/{session_id}/notes", response_model=UserNoteOut, status_code=status.HTTP_201_CREATED)
async def add_user_note(session_id: str, payload: UserNoteIn, request: Request) -> UserNoteOut:
    from datetime import UTC, datetime

    from app.domain.models import UserNote
    from app.infrastructure.persistence.sqlite import new_id

    container = get_container(request.app)
    try:
        session = await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    now = datetime.now(tz=UTC)
    at_ms = payload.at_ms
    if at_ms is None:
        # Sem momento informado: o instante atual da gravação.
        end = session.ended_at or now
        at_ms = max(0, int((min(now, end) - session.started_at).total_seconds() * 1000))
    note = UserNote(
        id=new_id(), session_id=session_id, at_ms=at_ms, text=payload.text.strip(), created_at=now, kind=payload.kind
    )
    await container.store.add_user_note(note)
    await container.bus.publish({"type": "note", "status": "added", "session_id": session_id, "note_id": note.id})
    return UserNoteOut.from_domain(note)


@router.patch("/{session_id}/notes/{note_id}", response_model=list[UserNoteOut])
async def update_user_note(session_id: str, note_id: str, payload: UserNoteUpdateIn, request: Request) -> list[UserNoteOut]:
    container = get_container(request.app)
    text = payload.text.strip() if payload.text is not None else None
    changed = await container.store.update_user_note(
        session_id, note_id, text, kind=payload.kind, set_kind="kind" in payload.model_fields_set
    )
    if not changed:
        raise _missing(request)
    await container.bus.publish({"type": "note", "status": "updated", "session_id": session_id, "note_id": note_id})
    return [UserNoteOut.from_domain(item) for item in await container.store.list_user_notes(session_id)]


@router.post("/{session_id}/notes/{note_id}/expand", response_model=NoteExpandOut)
async def expand_user_note(
    session_id: str,
    note_id: str,
    request: Request,
    ui_language: str | None = Query(default=None),
) -> NoteExpandOut:
    from app.application.notes import expand_note

    container = get_container(request.app)
    setup = await container.setup.status()
    if not setup.summarize_ready:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=setup.llm.message or ui_message(container.settings.ui_language, "llm_not_ready"),
        )
    note = await container.store.get_user_note(session_id, note_id)
    if note is None:
        raise _missing(request)
    try:
        text = await expand_note(container.llm, container.store, note, ui_language or container.settings.ui_language)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=ui_message(ui_language or container.settings.ui_language, "llm_not_ready"),
        ) from exc
    return NoteExpandOut(text=text)


@router.delete("/{session_id}/advisor/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_advisor_comment(session_id: str, comment_id: str, request: Request) -> None:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    if not await container.store.delete_advisor_comment(session_id, comment_id):
        raise _missing(request)
    await container.bus.publish({"type": "advisor", "session_id": session_id, "removed": [comment_id]})


@router.put("/{session_id}/advisor/{comment_id}/relevant", response_model=AdvisorCommentOut)
async def set_advisor_relevant(
    session_id: str, comment_id: str, payload: AdvisorRelevantIn, request: Request
) -> AdvisorCommentOut:
    """Sim / Não / desfaz (null). Só um comentário visível desta sessão: escondido pela fonte na lixeira dá 404."""
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    if not any(item.id == comment_id for item in await container.store.list_advisor_comments(session_id)):
        raise _missing(request)
    await container.store.set_advisor_relevance(session_id, comment_id, payload.relevant)
    comment = next((item for item in await container.store.list_advisor_comments(session_id) if item.id == comment_id),
                   None)
    if comment is None:  # apagado entre as duas leituras
        raise _missing(request)
    if container.advisor is not None:
        container.advisor.feedback_changed()
    out = comment_out(comment)
    await container.bus.publish({"type": "advisor", "session_id": session_id, "silent": True, "comment": out})
    return AdvisorCommentOut(**out)


@router.delete("/{session_id}/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user_note(session_id: str, note_id: str, request: Request) -> None:
    container = get_container(request.app)
    if not await container.store.delete_user_note(session_id, note_id):
        raise _missing(request)


async def _voices_out(container: AppContainer, session_id: str) -> VoicesOut:
    voices = container.voices
    segments = await container.store.list_segments(session_id)
    names = await container.speakers.name_map()
    printed = await container.store.voiceprint_people()
    summary = await voices.voices(session_id) if voices is not None else []
    total = sum(item.talk_ms for item in summary)
    return VoicesOut(
        engine_ready=bool(voices and voices.available()),
        model=voices.model_id() if voices else "",
        live=bool(voices and voices.is_live(session_id)),
        voices=[
            VoiceOut.from_domain(item, names=names, total_ms=total, printed=printed) for item in summary
        ],
        segments=[SegmentOut.from_domain(item, names) for item in segments],
    )


@router.get("/{session_id}/voices", response_model=VoicesOut)
async def session_voices(session_id: str, request: Request) -> VoicesOut:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    return await _voices_out(container, session_id)


@router.post("/{session_id}/voices/refine", response_model=VoicesOut)
async def refine_voices(session_id: str, request: Request) -> VoicesOut:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    voices = container.voices
    if voices is not None and voices.available():
        await voices.refine(session_id, final=not voices.is_live(session_id))
    return await _voices_out(container, session_id)


@router.put("/{session_id}/voices/{cluster}", response_model=VoicesOut)
async def assign_voice(
    session_id: str,
    cluster: str,
    payload: VoiceAssignIn,
    request: Request,
) -> VoicesOut:
    container = get_container(request.app)
    locale = container.settings.ui_language
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    voices = container.voices
    if voices is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ui_message(locale, "voice_unavailable"))
    segments = await container.store.list_segments(session_id)
    if not any(item.speaker_cluster == cluster for item in segments):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ui_message(locale, "voice_not_found"))
    person_id = payload.person_id or None
    if payload.name and payload.name.strip():
        person = await container.speakers.create_person(payload.name)
        person_id = person.id
    elif person_id and await container.store.get_person(person_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=ui_message(locale, "voice_not_found"))
    await voices.assign(session_id, cluster, person_id)
    if person_id:
        participants = [item.id for item in await container.speakers.participants(session_id)]
        if person_id not in participants:
            await container.speakers.set_participants(session_id, [*participants, person_id])
        if container.capture.state.session_id == session_id:
            await container.capture.set_participants(
                session_id, [item.id for item in await container.speakers.participants(session_id)]
            )
    return await _voices_out(container, session_id)


@router.post("/{session_id}/speakers/assign", response_model=list[SegmentOut])
async def assign_speakers(session_id: str, request: Request) -> list[SegmentOut]:
    container = get_container(request.app)
    try:
        await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    segments = await container.speakers.assign_from_context(session_id)
    names = await container.speakers.name_map()
    return [SegmentOut.from_domain(item, names) for item in segments]


@router.get("/{session_id}/audio")
async def session_audio(session_id: str, request: Request):
    container = get_container(request.app)
    try:
        session = await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    path: Path = session_recording_path(container.settings, session.id)
    if not path.is_file() or path.stat().st_size <= 44:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ui_message(container.settings.ui_language, "audio_missing"),
        )
    return FileResponse(
        path,
        media_type="audio/wav",
        filename=_download_name(session.title, session.id, ".wav"),
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=60"},
    )


@router.get("/{session_id}/export")
async def export_session(
    session_id: str,
    request: Request,
    format: str = Query(default="markdown", pattern="^(markdown|json|pdf|docx)$"),
    parts: str = Query(default="all", pattern="^(all|notes|transcript)$"),
):
    container = get_container(request.app)
    try:
        session = await container.sessions.get(session_id)
    except KeyError:
        raise _missing(request) from None
    filename_base = _download_name(session.title, session.id, "")
    locale = container.settings.ui_language
    if format == "markdown":
        content = await container.sessions.export_markdown(session_id, locale, parts=parts)
        return PlainTextResponse(
            content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.md"'},
        )
    if format in {"pdf", "docx"}:
        segments = await container.store.list_segments(session_id)
        summary = await container.store.get_summary(session_id)
        people = await container.store.list_people()
        participants = await container.store.list_session_participants(session_id)
        advisor = await container.store.list_advisor_comments(session_id)
        if format == "pdf":
            payload = export_pdf(session, segments, summary, people, locale, participants, parts=parts, advisor=advisor)
            return Response(
                content=payload,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="{filename_base}.pdf"'},
            )
        payload = export_docx(session, segments, summary, people, locale, participants, parts=parts, advisor=advisor)
        return Response(
            content=payload,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{filename_base}.docx"'},
        )
    detail = await get_session(session_id, request, include=None)
    keep = {item.id for item in exportable(await container.store.list_advisor_comments(session_id))}
    detail.advisor_comments = [item for item in detail.advisor_comments if item.id in keep]
    return JSONResponse(
        # O voto (relevant) é da tela, nunca do arquivo exportado.
        content=json.loads(detail.model_dump_json(exclude={"advisor_comments": {"__all__": {"relevant"}}})),
        headers={"Content-Disposition": f'attachment; filename="{filename_base}.json"'},
    )
