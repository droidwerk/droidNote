from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path

from app.application.retention import parse_days
from app.core.config import Settings, parse_recordings_dir
from app.core.i18n import (
    CAPTURE_LANGUAGES,
    UI_LANGUAGES,
    normalize_ui_language,
    read_install_language,
    ui_message,
)
from app.core.logging import get_logger
from app.core.hardware import (
    DISK_MARGIN,
    OLLAMA_DOWNLOAD_GB,
    OLLAMA_INSTALLER_GB,
    WHISPER_DOWNLOAD_GB,
    advisor_heavy,
    available_ram_gb,
    gpu_name,
    disk_has_room,
    estimate_download_gb,
    suggest_note_model,
    suggest_whisper_model,
    total_ram_gb,
    vram_gb,
)
from app.core.user_errors import explain
from app.application import advisor_rules as rules
from app.application.advisor_web import WEB_DAY_MAX, WEB_SESSION_MAX
from app.domain.models import ADVISOR_KINDS, SetupComponentStatus, SetupStatus
from app.domain.ports import AsrPort, AudioCapturePort, SessionRepository
from app.infrastructure.asr.openai_engine import CLOUD_ASR_MODELS, normalize_cloud_asr_model
from app.infrastructure.asr.whisper_engine import catalog_whisper_models
from app.infrastructure.llm.ollama_manager import OLLAMA_CATALOG, find_installed_aliases
from app.infrastructure.llm.openai_chat import CLOUD_LLM_MODELS, normalize_cloud_llm_model
from app.infrastructure.llm.router import LlmRouter, normalize_provider
from app.schemas.api import BootstrapIn, SettingsIn, SettingsOut

UNATTENDED_FILE = "unattended.json"
ADVISOR_MODES = ("off", "ask", "auto", "quiet")

log = get_logger("setup")


async def advisor_mode(store: SessionRepository) -> str:
    """Modo do Conselheiro gravado; ausente ou desconhecido vale "off" (vem desligado)."""
    mode = await store.get_setting("advisor_mode")
    return mode if mode in ADVISOR_MODES else "off"


async def advisor_available(store: SessionRepository, provider: str) -> str:
    """Disponibilidade do Conselheiro: "ok" | "needs_openai" | "needs_key" | "needs_notice". Único chamador de
    rules.availability; o modo gravado não muda quando o motor muda."""
    key = (await store.get_setting("asr_api_key") or "").strip()
    accepted = await store.get_setting("openai_disclaimer_accepted") == "1"
    return rules.availability(provider=provider, has_key=bool(key), accepted=accepted)


ADVISOR_KINDS_OFF_DEFAULT = ("talk_time",)
ADVISOR_BALLOON_VALUES = (0, 10, 15, 30)


# Espécie de versão anterior -> as de hoje que herdam a escolha dela (ligada ou desligada).
_KINDS_RENAMED = {"suggestion": ("answer", "alert"), "recall": ("remind",), "fact": ("correct",),
                  "outside": (), "question": ()}


def current_kinds(kinds: list) -> set[str]:
    """Troca ids antigos pelos de hoje; o que não é espécie desta versão cai. Aplicar de novo dá o mesmo."""
    return {new for kind in kinds if isinstance(kind, str)
            for new in _KINDS_RENAMED.get(kind, (kind,)) if new in ADVISOR_KINDS}


async def advisor_kinds(store: SessionRepository) -> list[str]:
    """Espécies ligadas: as desta versão menos as que a pessoa desligou (o store guarda as desligadas, inclusive
    com ids antigos: são lidos pela tabela acima, sem regravar)."""
    try:
        off = json.loads(await store.get_setting("advisor_kinds_off") or "null")
    except ValueError:
        off = None
    if not isinstance(off, list):
        off = list(ADVISOR_KINDS_OFF_DEFAULT)
    off = current_kinds(off)
    return [kind for kind in ADVISOR_KINDS if kind not in off]


async def _advisor_int(store: SessionRepository, key: str, allowed: tuple[int, ...], default: int) -> int:
    raw = await store.get_setting(key)
    return int(raw) if raw in {str(value) for value in allowed} else default


async def advisor_balloon_s(store: SessionRepository) -> int:
    return await _advisor_int(store, "advisor_balloon_s", ADVISOR_BALLOON_VALUES, 15)


ADVISOR_TONES = ("neutral", "direct", "warm")
ADVISOR_LENGTHS = ("short", "normal")


async def advisor_style(store: SessionRepository) -> tuple[str, str, str]:
    """(instruções, tom, tamanho) da resposta do Conselheiro. Valor guardado fora da lista volta ao padrão."""
    tone = await store.get_setting("advisor_tone")
    length = await store.get_setting("advisor_length")
    return (
        (await store.get_setting("advisor_instructions")) or "",
        tone if tone in ADVISOR_TONES else "neutral",
        length if length in ADVISOR_LENGTHS else "short",
    )


async def migrate_cloud_model_setting(
    store: SessionRepository,
    key: str,
    saved: str | None,
    fallback: str,
    normalize: Callable[[str | None], str],
) -> str:
    """Modelo da OpenAI salvo em versões antigas: um descontinuado vira o equivalente
    atual e a troca fica gravada, sem o usuário mexer."""
    current = normalize(saved or fallback)
    if saved and current != saved:
        log.info("%s migrated from=%s to=%s", key, saved, current)
        await store.set_setting(key, current)
    return current


async def migrate_cloud_asr_setting(store: SessionRepository, saved: str | None, fallback: str) -> str:
    """Transcrição: gpt-4o-*-transcribe e whisper-1 viram gpt-transcribe."""
    return await migrate_cloud_model_setting(store, "asr_cloud_model", saved, fallback, normalize_cloud_asr_model)


async def migrate_cloud_llm_setting(store: SessionRepository, saved: str | None, fallback: str) -> str:
    """Notas: gpt-4o e gpt-4.1 viram os modelos atuais da mesma faixa de preço."""
    return await migrate_cloud_model_setting(store, "llm_cloud_model", saved, fallback, normalize_cloud_llm_model)


class SetupService:
    def __init__(
        self,
        settings: Settings,
        store: SessionRepository,
        audio: AudioCapturePort,
        asr: AsrPort,
        llm: LlmRouter,
        *,
        voice: object | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._audio = audio
        self._asr = asr
        self._llm = llm
        self._voice = voice
        self._voice_status: SetupComponentStatus | None = None
        self._voice_lock = asyncio.Lock()
        self._whisper_status = self._whisper_component()
        self._task: asyncio.Task[None] | None = None
        self._preload_task: asyncio.Task[None] | None = None
        # vram_gb() roda nvidia-smi (até 3 s): mede uma vez por processo.
        self._advisor_heavy_pc: bool | None = None

    def _advisor_heavy(self) -> bool:
        if self._settings.provider != "neste_pc":
            return False
        if self._advisor_heavy_pc is None:
            self._advisor_heavy_pc = advisor_heavy(total_ram_gb(), vram_gb())
        return self._advisor_heavy_pc

    @property
    def asr(self) -> AsrPort:
        """Motor de voz em uso (local ou nuvem), para quem transcreve fora da gravação."""
        return self._asr

    def _whisper_component(self) -> SetupComponentStatus:
        if self._asr.is_ready():
            return SetupComponentStatus(
                status="ready", progress=100, message=ui_message(self._settings.ui_language, "whisper_ready")
            )
        provider = getattr(self._asr, "provider", None) or self._settings.provider
        if provider == "openai":
            return SetupComponentStatus(
                status="missing",
                progress=0,
                message=ui_message(self._settings.ui_language, "openai_key_missing"),
            )
        return SetupComponentStatus(
            status="missing",
            progress=0,
            message=ui_message(self._settings.ui_language, "whisper_not_downloaded"),
        )

    def voice_component(self) -> SetupComponentStatus:
        locale = self._settings.ui_language
        if self._voice is None:
            return SetupComponentStatus(status="missing", progress=0, message=ui_message(locale, "voice_unavailable"))
        if self._voice_status is not None and self._voice_status.status in {"downloading", "error"}:
            return self._voice_status
        if self._voice.is_ready():  # type: ignore[attr-defined]
            return SetupComponentStatus(status="ready", progress=100, message=ui_message(locale, "voice_ready"))
        return SetupComponentStatus(status="missing", progress=0, message=ui_message(locale, "voice_missing"))

    async def download_voice(self) -> None:
        """Baixa o motor de voz (26 MB, conferido por SHA-256). Falha não bloqueia a captura."""
        voice = self._voice
        if voice is None or voice.is_ready():  # type: ignore[attr-defined]
            return
        if self._voice_lock.locked():
            return
        async with self._voice_lock:
            def progress(value: int, message: str) -> None:
                self._voice_status = SetupComponentStatus(
                    status="downloading" if value < 100 else "ready",
                    progress=value,
                    message=message,
                )

            try:
                progress(1, ui_message(self._settings.ui_language, "voice_downloading"))
                await asyncio.to_thread(voice.download, progress)  # type: ignore[attr-defined]
                self._voice_status = None
            except Exception as exc:
                log.warning("voice model download failed: %s", exc)
                self._voice_status = SetupComponentStatus(
                    status="error",
                    progress=0,
                    message=_friendly_download_error(exc, kind="voice"),
                )

    def _refresh_whisper_status(self) -> None:
        if self._whisper_status.status == "downloading":
            return
        current = self._whisper_component()
        if current.status == "ready" or self._whisper_status.status != "error":
            self._whisper_status = current

    async def status(self) -> SetupStatus:
        llm = await self._llm.status_component()
        self._refresh_whisper_status()
        disclaimer = (await self._store.get_setting("disclaimer_accepted")) == "1"
        probe = self._audio.probe()
        audio_ok = bool(probe.get("microphone"))
        audio_message = str(probe.get("message") or "")
        ram = max(available_ram_gb(), total_ram_gb() * 0.7)
        save_recordings = await self._save_recordings_flag()
        kind = (await self._store.get_setting("disclaimer_kind")) or "local"
        capture_ready = self._asr.is_ready()
        summarize_ready = llm.status == "ready"
        if capture_ready and summarize_ready:
            await self._store.set_setting("setup_complete", "1")
            await self._store.set_setting("bootstrap_pending", "0")
        setup_complete = (await self._store.get_setting("setup_complete")) == "1"
        return SetupStatus(
            llm=llm,
            whisper=self._whisper_status,
            voice=self.voice_component(),
            disclaimer_accepted=disclaimer,
            audio_ok=audio_ok,
            capture_ready=capture_ready,
            summarize_ready=summarize_ready,
            audio_message=audio_message,
            provider=self._settings.provider,
            ram_gb=ram,
            suggested_note_model=suggest_note_model(ram),
            suggested_whisper_model=suggest_whisper_model(ram),
            ollama_binary=bool(self._llm.local.find_binary()),
            save_recordings=save_recordings,
            disclaimer_kind=kind,
            setup_complete=setup_complete,
        )

    async def plan(self) -> dict[str, object]:
        ram = max(available_ram_gb(), total_ram_gb() * 0.7)
        catalog = await self.list_models()
        save_recordings = await self._save_recordings_flag()
        need_installer = not bool(self._llm.local.find_binary())
        whisper_installed = any(
            row.get("id") == self._settings.whisper_model and row.get("installed")
            for row in catalog["whisper"]
        )
        note_installed = any(
            row.get("id") == self._llm.local.model and row.get("installed")
            for row in catalog["ollama"]
        )
        download = estimate_download_gb(
            whisper_id=self._settings.whisper_model,
            note_id=self._llm.local.model,
            need_installer=need_installer,
            whisper_installed=bool(whisper_installed),
            note_installed=bool(note_installed),
        )
        disk_ok, free, needed = disk_has_room(self._settings.data_dir, download)
        return {
            "ram_gb": ram,
            "total_ram_gb": total_ram_gb(),
            "free_ram_gb": available_ram_gb(),
            "gpu_name": gpu_name(),
            "vram_gb": vram_gb(),
            "suggested_note_model": suggest_note_model(ram),
            "suggested_whisper_model": suggest_whisper_model(ram),
            "ollama_binary": bool(self._llm.local.find_binary()),
            "ollama_online": catalog["ollama_online"],
            "current_note_model": self._llm.local.model,
            "current_whisper_model": self._settings.whisper_model,
            "provider": self._settings.provider,
            "whisper": catalog["whisper"],
            "ollama": catalog["ollama"],
            "asr_cloud": catalog["asr_cloud"],
            "llm_cloud": catalog["llm_cloud"],
            "save_recordings": save_recordings,
            "free_disk_gb": free,
            "download_gb": download,
            "required_disk_gb": needed,
            "disk_ok": disk_ok,
            "disk_margin": DISK_MARGIN,
            "whisper_download_gb": WHISPER_DOWNLOAD_GB,
            "ollama_download_gb": OLLAMA_DOWNLOAD_GB,
            "ollama_installer_gb": OLLAMA_INSTALLER_GB,
        }

    async def accept_disclaimer(self, kind: str = "local") -> None:
        cleaned = "openai" if kind == "openai" else "local"
        await self._store.set_setting("disclaimer_accepted", "1")
        await self._store.set_setting("disclaimer_kind", cleaned)
        if cleaned == "openai":
            await self._store.set_setting("openai_disclaimer_accepted", "1")

    async def apply_unattended(self) -> bool:
        """First run without the wizard, when an installer script left ``unattended.json``.

        The file is written by ``install.ps1`` (used by people and by AI agents such as
        Claude Code). It is consumed once: accept the local-processing notice, pick the
        models the hardware recommends and start the same bootstrap the wizard would.
        The wizard then opens straight on the progress screen.
        """
        marker = self._settings.data_dir / UNATTENDED_FILE
        if not marker.exists():
            return False
        try:
            raw = json.loads(marker.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            raw = {}
        payload = raw if isinstance(raw, dict) else {}
        already_done = (await self._store.get_setting("setup_complete")) == "1"
        accepted = (await self._store.get_setting("disclaimer_accepted")) == "1"
        if already_done or accepted:
            self._remove_marker(marker)
            log.info("unattended setup skipped: this PC was already set up")
            return False
        language = str(payload.get("language") or "").strip().lower()[:2]
        if language:
            try:
                await self.apply_settings(SettingsIn(ui_language=language, language=language))
            except Exception:
                log.info("unattended setup: language %r not applied", language)
        ram = max(available_ram_gb(), total_ram_gb() * 0.7)
        note_model = suggest_note_model(ram, vram=vram_gb())
        whisper_model = suggest_whisper_model(ram, vram=vram_gb())
        # Ordem importa: start_bootstrap grava bootstrap_pending antes do aviso aceito e
        # o marcador só some no fim. Se o app cair no meio, a próxima abertura retoma.
        await self.start_bootstrap(
            BootstrapIn(
                provider="neste_pc",
                ollama_model=note_model,
                whisper_model=whisper_model,
                save_recordings=True,
            )
        )
        await self.accept_disclaimer("local")
        await self._store.set_setting("unattended_source", str(payload.get("agent") or "install.ps1")[:60])
        self._remove_marker(marker)
        log.info("unattended setup started: %s + %s", whisper_model, note_model)
        return True

    @staticmethod
    def _remove_marker(marker: Path) -> None:
        try:
            marker.unlink()
        except OSError:
            log.warning("unattended marker could not be removed: %s", marker)

    async def resume_bootstrap(self) -> bool:
        """Retoma na subida um bootstrap que ficou pela metade (app fechou durante o download)."""
        if (await self._store.get_setting("setup_complete")) == "1":
            return False
        if (await self._store.get_setting("bootstrap_pending")) != "1":
            return False
        await self.start_bootstrap()
        log.info("setup bootstrap resumed after restart")
        return True

    async def start_bootstrap(self, payload: BootstrapIn | None = None) -> None:
        # Gravado antes de tudo: se o processo cair, resume_bootstrap sabe que falta terminar.
        await self._store.set_setting("bootstrap_pending", "1")
        if payload is not None:
            await self.apply_settings(
                SettingsIn(
                    provider=payload.provider,
                    ollama_model=payload.ollama_model,
                    whisper_model=payload.whisper_model,
                    save_recordings=payload.save_recordings,
                )
            )
        if self._task and not self._task.done():
            return
        if self._settings.provider != "openai" and not self._asr.is_ready():
            # Já marca "baixando": o assistente abre na tela de progresso mesmo se consultar
            # o status antes de a tarefa chegar ao Whisper (ela checa o disco primeiro).
            self._whisper_status = SetupComponentStatus(status="downloading", progress=1, message="Baixando modelo de transcrição")
        self._task = asyncio.create_task(self._run_bootstrap())

    async def _run_bootstrap(self) -> None:
        await self._bootstrap()
        # Falha mantém bootstrap_pending=1, e a próxima abertura tenta de novo.
        if self._asr.is_ready() and (await self._llm.status_component()).status == "ready":
            await self._store.set_setting("setup_complete", "1")
            await self._store.set_setting("bootstrap_pending", "0")

    async def _bootstrap(self) -> None:
        def whisper_progress(progress: int, message: str) -> None:
            self._whisper_status = SetupComponentStatus(
                status="downloading" if progress < 100 else "ready",
                progress=progress,
                message=message,
            )

        if self._settings.provider == "openai":
            if self._asr.is_ready():
                whisper_progress(100, "Transcrição pela API OpenAI — sem download local")
            else:
                self._whisper_status = SetupComponentStatus(
                    status="error",
                    progress=0,
                    message=explain(
                        "Falta a chave da API OpenAI.",
                        severe=True,
                        app_will="O DroidNote não vai transcrever na nuvem sem ela.",
                        user_can="Cole a chave em Preferências ou volte e escolha “neste computador”.",
                    ),
                )
            try:
                await self._llm.ensure_ready()
            except Exception:
                return
            return

        if not await self._guard_disk():
            return

        try:
            if not self._asr.is_ready():
                whisper_progress(1, "Baixando modelo de transcrição")
                await asyncio.to_thread(self._asr.download, whisper_progress)
            else:
                whisper_progress(100, "Modelo de transcrição pronto")
        except Exception as exc:
            self._whisper_status = SetupComponentStatus(
                status="error",
                progress=0,
                message=_friendly_download_error(exc, kind="whisper"),
            )

        await self.download_voice()

        try:
            await self._llm.ensure_ready()
        except Exception as exc:
            if self._llm.local.component.status != "error":
                self._llm.local.component = SetupComponentStatus(
                    status="error",
                    progress=0,
                    message=_friendly_download_error(exc, kind="ollama"),
                )
            return

    async def _guard_disk(self) -> bool:
        note_installed = False
        if await self._llm.local.is_server_up():
            note_installed = await self._llm.local.has_model()
        download = estimate_download_gb(
            whisper_id=self._settings.whisper_model,
            note_id=self._settings.ollama_model,
            need_installer=self._llm.local.find_binary() is None,
            whisper_installed=self._asr.is_ready(),
            note_installed=note_installed,
        )
        ok, free, needed = disk_has_room(self._settings.data_dir, download)
        if ok:
            return True
        missing = max(0.0, needed - free)
        message = explain(
            f"Neste disco há {free:.1f} GB livres, e o download precisa de cerca de {needed:.1f} GB.",
            severe=True,
            app_will="O DroidNote não começou o download para não encher o disco.",
            user_can=f"Liberar pelo menos {missing:.1f} GB e tocar em Tentar de novo.",
        )
        self._whisper_status = SetupComponentStatus(status="error", progress=0, message=message)
        self._llm.local.component = SetupComponentStatus(status="error", progress=0, message=message)
        return False

    def _preload_asr(self) -> None:
        """Baixa ou recarrega o Whisper local em segundo plano para a próxima gravação começar na hora."""
        asr = self._asr
        if getattr(asr, "provider", self._settings.provider) == "openai":
            return
        local = getattr(asr, "local", asr)

        async def _ensure() -> None:
            def whisper_progress(progress: int, message: str) -> None:
                self._whisper_status = SetupComponentStatus(
                    status="downloading" if progress < 100 else "ready",
                    progress=progress,
                    message=message,
                )

            try:
                if hasattr(local, "download") and not local.is_ready():
                    whisper_progress(1, "Baixando modelo de transcrição")
                    await asyncio.to_thread(local.download, whisper_progress)
                if hasattr(local, "load") and local.is_ready():
                    await asyncio.to_thread(local.load)
            except Exception as exc:
                log.exception("whisper preload failed")
                self._whisper_status = SetupComponentStatus(
                    status="error",
                    progress=0,
                    message=_friendly_download_error(exc, kind="whisper"),
                )

        if self._preload_task and not self._preload_task.done():
            self._preload_task.cancel()
        self._preload_task = asyncio.create_task(_ensure())

    async def start_llm(self) -> None:
        """Liga só o servidor local já instalado: nada de instalar ou baixar sem pedir."""
        local = getattr(self._llm, "local", None)
        if local is None or self._settings.provider == "openai":
            return
        if await local.is_server_up():
            return
        binary = local.find_binary()
        if binary is None:
            raise RuntimeError("not_installed")
        await asyncio.to_thread(local._serve, binary)
        for _ in range(30):
            if await local.is_server_up():
                return
            await asyncio.sleep(0.5)
        raise RuntimeError("no_response")

    async def apply_settings(self, payload: SettingsIn) -> None:
        asr = self._asr
        asr_changed = False
        if payload.whisper_model:
            model = payload.whisper_model
            changed = model != self._settings.whisper_model
            self._settings.whisper_model = model
            if hasattr(asr, "model_size"):
                asr.model_size = model
            if changed and hasattr(asr, "unload"):
                asr.unload()
                asr_changed = True
            await self._store.set_setting("whisper_model", model)
        if payload.ollama_model:
            self._llm.set_model(payload.ollama_model)
            self._settings.ollama_model = payload.ollama_model
            await self._store.set_setting("ollama_model", payload.ollama_model)
        if payload.mic_only_default is not None:
            await self._store.set_setting(
                "mic_only_default", "1" if payload.mic_only_default else "0"
            )
        if payload.whisper_device:
            policy = payload.whisper_device.lower().strip()
            if policy in {"auto", "cpu", "cuda"}:
                changed = policy != self._settings.whisper_device
                self._settings.whisper_device = policy
                if hasattr(asr, "device_policy"):
                    asr.device_policy = policy
                if changed and policy == "cuda" and hasattr(asr, "clear_cpu_cache"):
                    asr.clear_cpu_cache()
                if changed and hasattr(asr, "unload"):
                    asr.unload()
                    asr_changed = True
                await self._store.set_setting("whisper_device", policy)
        if payload.language is not None:
            language = payload.language.strip().lower() or "pt"
            if language in CAPTURE_LANGUAGES:
                self._settings.language = language
                await self._store.set_setting("language", language)
        if payload.ui_language is not None:
            ui_language = payload.ui_language.strip().lower()
            if ui_language in UI_LANGUAGES:
                self._settings.ui_language = ui_language
                await self._store.set_setting("ui_language", ui_language)
        if payload.asr_cloud_model:
            model = normalize_cloud_asr_model(payload.asr_cloud_model)
            self._settings.asr_cloud_model = model
            openai = getattr(asr, "openai", None)
            if openai is not None:
                openai.model = model
            await self._store.set_setting("asr_cloud_model", model)
        if payload.llm_cloud_model:
            model = normalize_cloud_llm_model(payload.llm_cloud_model)
            self._settings.llm_cloud_model = model
            self._llm.set_cloud_model(model)
            await self._store.set_setting("llm_cloud_model", model)
        if payload.asr_api_key is not None:
            key = payload.asr_api_key.strip()
            if not _is_masked_key(key):
                setter = getattr(asr, "set_api_key", None)
                if callable(setter):
                    setter(key)
                else:
                    openai = getattr(asr, "openai", None)
                    if openai is not None:
                        openai.api_key = key
                self._llm.set_api_key(key)
                await self._store.set_setting("asr_api_key", key)
        if payload.provider:
            provider = normalize_provider(payload.provider)
            if provider != self._settings.provider:
                asr_changed = True
            self._settings.provider = provider
            setter = getattr(asr, "set_provider", None)
            if callable(setter):
                setter(provider)
            elif hasattr(asr, "provider"):
                asr.provider = provider
            self._llm.set_provider(provider)
            await self._store.set_setting("provider", provider)
        if payload.self_person_id is not None:
            await self._store.set_setting("self_person_id", payload.self_person_id.strip())
        if payload.recordings_dir is not None:
            from app.application.sessions import remember_recordings_dir

            folder = parse_recordings_dir(payload.recordings_dir, self._settings.data_dir)
            await remember_recordings_dir(self._store, self._settings.resolve_recordings_dir(), folder)
            self._settings.recordings_dir = folder
            await self._store.set_setting("recordings_dir", str(folder))
        if payload.save_recordings is not None:
            await self._store.set_setting(
                "save_recordings", "1" if payload.save_recordings else "0"
            )
        if payload.openai_disclaimer_accepted:
            await self._store.set_setting("openai_disclaimer_accepted", "1")
        if payload.meeting_detection is not None:
            from app.application.meetings import normalize_mode

            await self._store.set_setting("meeting_detection", normalize_mode(payload.meeting_detection))
        if payload.calendar_ics_url is not None:
            from app.infrastructure.calendar.ics import CalendarError, normalize_url

            raw = payload.calendar_ics_url.strip()
            if raw:
                try:
                    raw = normalize_url(raw)
                except CalendarError as exc:
                    raise ValueError(str(exc)) from exc
            # Gravar blocos "Ocupado" vale só para a agenda em que o usuário ligou (LGPD art. 6, I e VI).
            if (await self._store.get_setting("calendar_record_busy")) == "1" and raw != (
                (await self._store.get_setting("calendar_ics_url")) or ""
            ):
                await self._store.set_setting("calendar_record_busy", "0")
            await self._store.set_setting("calendar_ics_url", raw)
            # Primeira conexão: grava "1" explícito; só quem atualizou com agenda fica sem a chave.
            if raw and (await self._store.get_setting("calendar_auto_record")) is None:
                await self._store.set_setting("calendar_auto_record", "1")
        if payload.consent_message is not None:
            await self._store.set_setting("consent_message", payload.consent_message.strip())
        if payload.retention_audio_days is not None:
            await self._store.set_setting("retention_audio_days", str(payload.retention_audio_days))
        if payload.retention_transcript_days is not None:
            await self._store.set_setting("retention_transcript_days", str(payload.retention_transcript_days))
        if payload.auto_gain is not None:
            await self._store.set_setting("auto_gain", "1" if payload.auto_gain else "0")
        if payload.headphones is not None:
            await self._store.set_setting("headphones", "1" if payload.headphones else "0")
        if payload.auto_summary is not None:
            await self._store.set_setting("auto_summary", "1" if payload.auto_summary else "0")
        if payload.silence_alert is not None:
            await self._store.set_setting("silence_alert", "1" if payload.silence_alert else "0")
        if payload.calendar_auto_record is not None:
            await self._store.set_setting("calendar_auto_record", "1" if payload.calendar_auto_record else "0")
            await self._store.set_setting("calendar_auto_record_offer", "0")
        if payload.calendar_record_busy is not None:
            await self._store.set_setting("calendar_record_busy", "1" if payload.calendar_record_busy else "0")
        if payload.advisor_mode is not None:
            await self._store.set_setting("advisor_mode", payload.advisor_mode)
        if payload.advisor_kinds is not None:
            # O store guarda as desligadas, só com ids de hoje: uma espécie nova chega no padrão dela.
            on = current_kinds(payload.advisor_kinds)
            off = [kind for kind in ADVISOR_KINDS if kind not in on]
            await self._store.set_setting("advisor_kinds_off", json.dumps(off))
        if payload.advisor_balloon_s is not None:
            await self._store.set_setting("advisor_balloon_s", str(payload.advisor_balloon_s))
        if self._settings.provider != "openai":
            # Pesquisa só existe com o motor OpenAI; ao voltar para ele, a pessoa liga de novo vendo o preço.
            await self._store.set_setting("advisor_web", "0")
        elif payload.advisor_web is not None:
            await self._store.set_setting("advisor_web", "1" if payload.advisor_web else "0")
        if payload.advisor_instructions is not None:
            await self._store.set_setting("advisor_instructions", payload.advisor_instructions.strip())
        if payload.advisor_tone is not None:
            await self._store.set_setting("advisor_tone", payload.advisor_tone)
        if payload.advisor_length is not None:
            await self._store.set_setting("advisor_length", payload.advisor_length)
        if asr_changed:
            self._preload_asr()

    async def settings_out(self) -> SettingsOut:
        mic_only = (await self._store.get_setting("mic_only_default")) == "1"
        stored_key = await self._store.get_setting("asr_api_key")
        key = stored_key or ""
        openai = getattr(self._asr, "openai", None)
        if openai is not None and getattr(openai, "api_key", ""):
            key = openai.api_key
        self_person = await self._store.get_setting("self_person_id")
        openai_ok = (await self._store.get_setting("openai_disclaimer_accepted")) == "1"
        kind = (await self._store.get_setting("disclaimer_kind")) or "local"
        stored_ui = await self._store.get_setting("ui_language")
        ui_language = stored_ui or read_install_language(self._settings.data_dir)
        ui_language = normalize_ui_language(ui_language or self._settings.ui_language)
        self._settings.ui_language = ui_language
        calendar = (await self._store.get_setting("calendar_ics_url")) or ""
        instructions, tone, length = await advisor_style(self._store)
        return SettingsOut(
            whisper_model=self._settings.whisper_model,
            ollama_model=self._llm.local.model,
            mic_only_default=mic_only,
            whisper_device=self._settings.whisper_device,
            provider=self._settings.provider,
            asr_cloud_model=self._settings.asr_cloud_model,
            llm_cloud_model=self._settings.llm_cloud_model,
            has_api_key=bool(key.strip()),
            api_key_hint=key.strip()[-4:] if len(key.strip()) >= 4 else "",
            language=self._settings.language or "pt",
            ui_language=ui_language,
            data_dir=str(self._settings.data_dir),
            recordings_dir=str(self._settings.resolve_recordings_dir()),
            self_person_id=self_person or "",
            save_recordings=await self._save_recordings_flag(),
            openai_disclaimer_accepted=openai_ok,
            disclaimer_kind=kind,
            meeting_detection=await self._meeting_mode(),
            has_calendar=bool(calendar),
            calendar_hint=_url_host(calendar),
            consent_message=(await self._store.get_setting("consent_message")) or "",
            retention_audio_days=parse_days(await self._store.get_setting("retention_audio_days")),
            retention_transcript_days=parse_days(await self._store.get_setting("retention_transcript_days")),
            auto_gain=(await self._store.get_setting("auto_gain")) != "0",
            headphones=(await self._store.get_setting("headphones")) == "1",
            auto_summary=(await self._store.get_setting("auto_summary")) != "0",
            silence_alert=(await self._store.get_setting("silence_alert")) != "0",
            calendar_auto_record=(await self._store.get_setting("calendar_auto_record")) != "0",
            calendar_auto_record_offer=(await self._store.get_setting("calendar_auto_record_offer")) == "1",
            calendar_record_busy=(await self._store.get_setting("calendar_record_busy")) == "1",
            advisor_mode=await advisor_mode(self._store),
            advisor_heavy=self._advisor_heavy(),
            advisor_kinds=await advisor_kinds(self._store),
            advisor_available=await advisor_available(self._store, self._llm.provider),
            advisor_balloon_s=await advisor_balloon_s(self._store),
            advisor_web=(await self._store.get_setting("advisor_web")) == "1",
            advisor_web_day_max=WEB_DAY_MAX,
            advisor_web_session_max=WEB_SESSION_MAX,
            advisor_instructions=instructions,
            advisor_tone=tone,
            advisor_length=length,
        )

    async def _meeting_mode(self) -> str:
        from app.application.meetings import normalize_mode

        return normalize_mode(await self._store.get_setting("meeting_detection"))

    async def test_api_key(self, key: str | None) -> tuple[bool, str]:
        tester = getattr(self._asr, "test_api_key", None)
        if callable(tester):
            return tester(key)
        openai = getattr(self._asr, "openai", None)
        if openai is not None and hasattr(openai, "test_key"):
            return openai.test_key(key)
        stored = (key if key is not None else await self._store.get_setting("asr_api_key")) or ""
        if not stored.strip():
            return False, "Informe uma chave da API OpenAI."
        return False, "Motor OpenAI indisponível neste modo."

    async def list_models(self) -> dict[str, object]:
        whisper = catalog_whisper_models(self._settings.models_dir, self._settings.whisper_model)
        for row in whisper:
            row["learn_more"] = _whisper_learn_more(str(row["id"]))
        ollama_online = await self._llm.local.is_server_up()
        installed: set[str] = set()
        ollama_rows: list[dict[str, str | bool]] = []
        for item in await self._llm.local.list_models():
            installed.add(item["id"])
            ollama_rows.append(
                {
                    "id": item["id"],
                    "label": item["label"],
                    "installed": True,
                    "source": "ollama",
                    "detail": item.get("detail") or "",
                    "recommended": _is_recommended(item["id"]),
                    "learn_more": _ollama_learn_more(item["id"]),
                }
            )
        # gemma4:latest no disco com os mesmos pesos de gemma4:e4b: conta como instalado.
        try:
            aliases = await find_installed_aliases([model_id for model_id, _ in OLLAMA_CATALOG], installed)
        except Exception:
            aliases = {}
        for model_id, label in OLLAMA_CATALOG:
            if any(row["id"] == model_id for row in ollama_rows):
                continue
            alias = aliases.get(model_id)
            ollama_rows.append(
                {
                    "id": model_id,
                    "label": label,
                    "installed": bool(alias) or _ollama_name_present(model_id, installed),
                    "source": "ollama",
                    "detail": f"= {alias}" if alias else "",
                    "recommended": _is_recommended(model_id),
                    "learn_more": _ollama_learn_more(model_id),
                }
            )
        current = self._llm.local.model
        if current and not any(row["id"] == current for row in ollama_rows):
            ollama_rows.insert(
                0,
                {
                    "id": current,
                    "label": current,
                    "installed": _ollama_name_present(current, installed),
                    "source": "ollama",
                    "detail": "" if ollama_online else "Servidor Ollama offline",
                    "recommended": _is_recommended(current),
                    "learn_more": _ollama_learn_more(current),
                },
            )
        return {
            "whisper": whisper,
            "ollama": ollama_rows,
            "asr_cloud": _cloud_rows(CLOUD_ASR_MODELS),
            "llm_cloud": _cloud_rows(CLOUD_LLM_MODELS),
            "ollama_online": ollama_online,
        }

    async def _save_recordings_flag(self) -> bool:
        stored = await self._store.get_setting("save_recordings")
        if stored is None:
            return True
        return stored != "0"

    def export_diagnostics(self) -> Path:
        from app.application.diagnostics import write_diagnostic_zip

        return write_diagnostic_zip(self._settings)


def _friendly_download_error(exc: BaseException, *, kind: str) -> str:
    text = str(exc).strip()
    if "adulterado" in text.lower() or "corrompido" in text.lower():
        return text if "impede" in text.lower() else explain(
            text,
            severe=True,
            app_will="O arquivo não foi executado.",
            user_can="Tente de novo. Se repetir, baixe o Ollama em ollama.com e volte ao DroidNote.",
        )
    if "espaço" in text.lower() or "disk" in text.lower() or "GB livres" in text:
        return text
    lowered = text.lower()
    # Certificado assinado por CA que não está no repositório do sistema:
    # proxy corporativo ou antivírus com inspeção de HTTPS no meio do caminho.
    tls_tokens = (
        "certificate_verify_failed",
        "certificate verify failed",
        "self-signed certificate",
        "self signed certificate",
        "ssl:",
    )
    if any(token in lowered for token in tls_tokens):
        return explain(
            "A rede deste PC inspeciona conexões HTTPS com um certificado próprio, e o download não conseguiu confiar nele.",
            severe=True,
            app_will="O DroidNote não baixou o modelo por um canal que não pôde verificar.",
            user_can=(
                (
                    "Instale o certificado da sua rede no Mac (app Acesso às Chaves, marcado como Sempre Confiar) "
                    if sys.platform == "darwin"
                    else "Instale o certificado da sua rede no Windows (Autoridades de Certificação Raiz Confiáveis) "
                )
                + "e toque em Tentar de novo. Em rede corporativa, peça isso ao TI. "
                "Numa rede sem inspeção, como um celular por tethering, o download também funciona."
            ),
        )
    network = any(token in lowered for token in ("timeout", "timed out", "connect", "network", "proxy", "403", "451"))
    if network:
        return explain(
            "A internet falhou no meio do download.",
            severe=True,
            app_will="O DroidNote parou e não trata o arquivo incompleto como pronto.",
            user_can="Verifique a rede, VPN ou firewall e toque em Tentar de novo.",
        )
    if kind == "voice":
        return explain(
            "Não deu para baixar o motor de voz.",
            severe=False,
            app_will="A transcrição funciona; os falantes ficam separados só por microfone e áudio do sistema.",
            user_can="Tente de novo em Preferências › Vozes quando a rede estiver estável.",
        )
    if kind == "whisper":
        return explain(
            "Não deu para baixar ou conferir o modelo de transcrição.",
            severe=True,
            app_will="A transcrição local fica pausada até isso funcionar.",
            user_can="Tente de novo. Se o antivírus bloqueou, permita o DroidNote e o download.",
        )
    return explain(
        text if text else "Não deu para preparar o motor de notas.",
        severe=True,
        app_will="O DroidNote não executou instalador nem modelo incompleto.",
        user_can="Tente de novo ou instale o Ollama em ollama.com e volte.",
    )


def _cloud_rows(catalog: tuple[tuple[str, str], ...]) -> list[dict[str, str | bool]]:
    return [
        {
            "id": model_id,
            "label": label,
            "installed": True,
            "source": "openai",
            "detail": "",
            "recommended": "recomendado" in label.lower(),
            "learn_more": "https://platform.openai.com/docs/models",
        }
        for model_id, label in catalog
    ]


def _is_recommended(model_id: str) -> bool:
    return any(model_id.startswith(item) for item, label in OLLAMA_CATALOG if "recomendado" in label.lower())


def _ollama_name_present(model_id: str, names: set[str]) -> bool:
    if not model_id:
        return False
    return model_id in names or any(
        name == model_id or name.startswith(model_id) or model_id.startswith(name)
        for name in names
    )


def _ollama_learn_more(model_id: str) -> str:
    name = model_id.split(":")[0].strip() or model_id
    return f"https://ollama.com/library/{name}"


def _whisper_learn_more(model_id: str) -> str:
    return f"https://huggingface.co/Systran/faster-whisper-{model_id}"


def _is_masked_key(value: str) -> bool:
    return bool(value) and set(value) <= {"•", "*"}


def _url_host(url: str) -> str:
    """Só o domínio: a URL do calendário é um segredo e não volta inteira para a tela."""
    from urllib.parse import urlparse

    return urlparse(url).hostname or "" if url else ""
