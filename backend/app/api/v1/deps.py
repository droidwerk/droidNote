from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from app.application.advisor import AdvisorService
from app.application.brief import BriefService
from app.application.bus import EventBus
from app.application.capture import CaptureService
from app.application.chat import ChatService
from app.application.mindmap import MindMapService
from app.application.documents import DocumentService
from app.application.meetings import MeetingWatcher
from app.application.memory import MemoryService
from app.application.retention import RetentionService
from app.application.tasks import TaskService
from app.application.templates import TemplateService
from app.application.sessions import SessionService
from app.application.setup import SetupService
from app.application.speakers import SpeakersService
from app.application.summarize import SummarizeService
from app.application.task_autodone import TaskAutoDone
from app.application.voices import VoiceService
from app.core.config import Settings
from app.infrastructure.llm.router import LlmRouter
from app.infrastructure.persistence.sqlite import SqliteStore


@dataclass
class AppContainer:
    settings: Settings
    store: SqliteStore
    bus: EventBus
    capture: CaptureService
    sessions: SessionService
    summarize: SummarizeService
    setup: SetupService
    llm: LlmRouter
    speakers: SpeakersService
    chat: ChatService
    voices: VoiceService | None = None
    meetings: MeetingWatcher | None = None
    templates: TemplateService | None = None
    tasks: TaskService | None = None
    brief: BriefService | None = None
    retention: RetentionService | None = None
    documents: DocumentService | None = None
    mindmaps: MindMapService | None = None
    memory: MemoryService | None = None
    autodone: TaskAutoDone | None = None
    advisor: AdvisorService | None = None


def get_container(app: FastAPI) -> AppContainer:
    return app.state.container
