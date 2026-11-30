"""Captura no macOS (14.2+) pelo helper Swift `droidnote-audiotap`.

O helper entrega PCM float32 mono no stdout. Aqui ele se apresenta com a mesma
interface do `soundcard`, então mix, fila do loopback e reconexão são os mesmos
do Windows (`WindowsWasapiCapture`).
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from app.core.logging import get_logger
from app.domain.ports import AudioCallback
from app.infrastructure.audio.windows_wasapi import WindowsWasapiCapture, names_match

log = get_logger("audio.macos")

HELPER_NAME = "droidnote-audiotap"
SYSTEM_ID = "system"
STALL_S = 5.0
# O microfone é o relógio da mixagem: sem dados por este tempo, entra silêncio
# para o áudio do sistema continuar sendo gravado.
MIC_GAP_S = 0.5
RETRY_S = 0.4

MESSAGES: dict[str, dict[str, str]] = {
    "pt": {
        "system": "Áudio do sistema",
        "mic_denied": "O macOS negou o microfone. Libere o DroidNote em Ajustes do Sistema > Privacidade e Segurança > Microfone e abra o app de novo.",
        "system_silent": "O áudio do sistema está chegando mudo. Libere o DroidNote em Ajustes do Sistema > Privacidade e Segurança > Gravação de Tela e Áudio do Sistema e abra o app de novo.",
        "system_failed": "Não foi possível capturar o áudio do sistema. Só o microfone está sendo gravado.",
        "unavailable": "Captura de áudio indisponível. O DroidNote precisa do macOS 14.2 ou mais novo.",
        "no_mic": "Nenhum microfone encontrado.",
        "mic_lost": "O microfone falhou. A gravação continua e o DroidNote tenta reconectar.",
        "mic_fallback": "O microfone escolhido não está disponível. Gravando com o microfone padrão.",
    },
    "en": {
        "system": "System audio",
        "mic_denied": "macOS denied the microphone. Allow DroidNote in System Settings > Privacy & Security > Microphone, then reopen the app.",
        "system_silent": "System audio is arriving silent. Allow DroidNote in System Settings > Privacy & Security > Screen & System Audio Recording, then reopen the app.",
        "system_failed": "System audio could not be captured. Only the microphone is being recorded.",
        "unavailable": "Audio capture unavailable. DroidNote needs macOS 14.2 or newer.",
        "no_mic": "No microphone found.",
        "mic_lost": "The microphone failed. Recording continues and DroidNote is trying to reconnect.",
        "mic_fallback": "The chosen microphone is unavailable. Recording with the default microphone.",
    },
    "es": {
        "system": "Audio del sistema",
        "mic_denied": "macOS denegó el micrófono. Autoriza DroidNote en Ajustes del Sistema > Privacidad y seguridad > Micrófono y vuelve a abrir la app.",
        "system_silent": "El audio del sistema llega en silencio. Autoriza DroidNote en Ajustes del Sistema > Privacidad y seguridad > Grabación de pantalla y audio del sistema y vuelve a abrir la app.",
        "system_failed": "No se pudo capturar el audio del sistema. Solo se está grabando el micrófono.",
        "unavailable": "Captura de audio no disponible. DroidNote necesita macOS 14.2 o posterior.",
        "no_mic": "No se encontró ningún micrófono.",
        "mic_lost": "El micrófono falló. La grabación continúa y DroidNote intenta reconectar.",
        "mic_fallback": "El micrófono elegido no está disponible. Grabando con el micrófono predeterminado.",
    },
    "it": {
        "system": "Audio di sistema",
        "mic_denied": "macOS ha negato il microfono. Autorizza DroidNote in Impostazioni di Sistema > Privacy e sicurezza > Microfono e riapri l'app.",
        "system_silent": "L'audio di sistema arriva muto. Autorizza DroidNote in Impostazioni di Sistema > Privacy e sicurezza > Registrazione schermo e audio di sistema e riapri l'app.",
        "system_failed": "Impossibile catturare l'audio di sistema. Si registra solo il microfono.",
        "unavailable": "Cattura audio non disponibile. DroidNote richiede macOS 14.2 o successivo.",
        "no_mic": "Nessun microfono trovato.",
        "mic_lost": "Il microfono ha smesso di funzionare. La registrazione continua e DroidNote prova a riconnettersi.",
        "mic_fallback": "Il microfono scelto non è disponibile. Registrazione con il microfono predefinito.",
    },
    "de": {
        "system": "Systemaudio",
        "mic_denied": "macOS hat das Mikrofon verweigert. Erlaube DroidNote unter Systemeinstellungen > Datenschutz & Sicherheit > Mikrofon und öffne die App neu.",
        "system_silent": "Das Systemaudio kommt stumm an. Erlaube DroidNote unter Systemeinstellungen > Datenschutz & Sicherheit > Bildschirm- & Systemaudioaufnahme und öffne die App neu.",
        "system_failed": "Das Systemaudio konnte nicht aufgenommen werden. Nur das Mikrofon wird aufgezeichnet.",
        "unavailable": "Audioaufnahme nicht verfügbar. DroidNote benötigt macOS 14.2 oder neuer.",
        "no_mic": "Kein Mikrofon gefunden.",
        "mic_lost": "Das Mikrofon ist ausgefallen. Die Aufnahme läuft weiter und DroidNote versucht, es neu zu verbinden.",
        "mic_fallback": "Das gewählte Mikrofon ist nicht verfügbar. Aufnahme mit dem Standardmikrofon.",
    },
    "fr": {
        "system": "Audio du système",
        "mic_denied": "macOS a refusé le microphone. Autorisez DroidNote dans Réglages Système > Confidentialité et sécurité > Microphone, puis rouvrez l'app.",
        "system_silent": "L'audio du système arrive muet. Autorisez DroidNote dans Réglages Système > Confidentialité et sécurité > Enregistrement de l'écran et de l'audio système, puis rouvrez l'app.",
        "system_failed": "Impossible de capturer l'audio du système. Seul le microphone est enregistré.",
        "unavailable": "Capture audio indisponible. DroidNote nécessite macOS 14.2 ou plus récent.",
        "no_mic": "Aucun microphone trouvé.",
        "mic_lost": "Le microphone a échoué. L'enregistrement continue et DroidNote tente de se reconnecter.",
        "mic_fallback": "Le microphone choisi n'est pas disponible. Enregistrement avec le microphone par défaut.",
    },
    "ru": {
        "system": "Системный звук",
        "mic_denied": "macOS запретила доступ к микрофону. Разрешите DroidNote в «Системные настройки > Конфиденциальность и безопасность > Микрофон» и перезапустите приложение.",
        "system_silent": "Системный звук приходит пустым. Разрешите DroidNote в «Системные настройки > Конфиденциальность и безопасность > Запись экрана и системного звука» и перезапустите приложение.",
        "system_failed": "Не удалось захватить системный звук. Записывается только микрофон.",
        "unavailable": "Захват звука недоступен. DroidNote требуется macOS 14.2 или новее.",
        "no_mic": "Микрофон не найден.",
        "mic_lost": "Сбой микрофона. Запись продолжается, DroidNote пытается переподключиться.",
        "mic_fallback": "Выбранный микрофон недоступен. Запись идёт с микрофона по умолчанию.",
    },
}


def helper_path() -> Path:
    directory = os.environ.get("DROIDNOTE_NATIVE_DIR")
    if directory:
        return Path(directory) / HELPER_NAME
    # Desenvolvimento: saída de backend/native/macos/build.sh.
    return Path(__file__).resolve().parents[3] / "native" / "macos" / "build" / HELPER_NAME


def run_helper(command: str):
    done = subprocess.run(
        [str(helper_path()), command], capture_output=True, timeout=5, check=True
    )
    return json.loads(done.stdout)


class _Stream:
    """Um processo do helper lido como um recorder do `soundcard`."""

    def __init__(self, args: list[str], stop: threading.Event, on_event: Callable[[str, str], None]) -> None:
        self._args = args
        # O microfone nunca derruba a mixagem. Já o tap do sistema não entrega nada
        # enquanto nada toca, então não tem "travamento" nem preenchimento.
        self._is_mic = args[0] == "mic"
        self._rate = int(args[-1])
        self._silent = False
        self._last = 0.0
        self._retry_at = 0.0
        self._stop = stop
        self._on_event = on_event
        self._process: subprocess.Popen[bytes] | None = None
        self._buffer = bytearray()
        self._waiting = False

    def __enter__(self) -> _Stream:
        self._spawn()
        return self

    def _spawn(self) -> None:
        self._waiting = False
        self._last = time.monotonic()
        self._process = subprocess.Popen(
            [str(helper_path()), *self._args],
            # O helper sai quando este pipe fecha, mesmo se o backend morrer à força.
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        threading.Thread(target=self._events, args=(self._process,), daemon=True).start()

    def __exit__(self, *_: object) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait(timeout=2)
        process.stdin.close()
        process.stdout.close()

    def _events(self, process: subprocess.Popen[bytes]) -> None:
        with process.stderr as lines:
            for line in lines:
                try:
                    item = json.loads(line)
                    name, detail = str(item["event"]), str(item.get("detail", ""))
                except (ValueError, KeyError, TypeError):
                    log.warning("helper: %s", line.decode(errors="replace").strip())
                    continue
                self._waiting = name == "waiting"
                self._on_event(name, detail)

    def record(self, numframes: int) -> np.ndarray:
        need = numframes * 4
        block = numframes / self._rate
        started = time.monotonic()
        while len(self._buffer) < need:
            if self._stop.is_set():
                raise RuntimeError("capture stopped")
            now = time.monotonic()
            wait = 0.2
            if self._is_mic:
                left = (block if self._silent else MIC_GAP_S) - (now - started)
                if left <= 0:
                    self._silent = True
                    return np.zeros(numframes, dtype=np.float32)
                wait = min(wait, left)
                if self._process is None and now >= self._retry_at:
                    try:
                        self._spawn()
                    except OSError as exc:
                        log.warning("mic helper restart failed: %s", exc)
                        self._retry_at = now + RETRY_S
            if self._process is None:
                self._stop.wait(wait)
                continue
            fd = self._process.stdout.fileno()
            if select.select([fd], [], [], wait)[0]:
                data = os.read(fd, 65536)
                if data:
                    self._buffer += data
                    self._last = time.monotonic()
                    self._waiting = self._silent = False
                elif self._is_mic:
                    self._drop()
                else:
                    raise RuntimeError("audio helper exited")
            elif self._is_mic and not self._waiting and now - self._last > STALL_S:
                self._drop()
        frames = np.frombuffer(bytes(self._buffer[:need]), dtype=np.float32)
        del self._buffer[:need]
        return frames

    def _drop(self) -> None:
        """Encerra o helper do microfone; o próximo record() sobe outro."""
        try:
            code = self._process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            code = None
        # 3 = dispositivo mudou (troca normal); 2 = permissão negada (já avisada).
        if code not in (2, 3):
            self._on_event("lost", f"exit {code}")
        self.__exit__()
        self._buffer.clear()
        self._retry_at = time.monotonic() + RETRY_S


class _Device:
    def __init__(
        self,
        ident: str,
        name: str,
        args: list[str],
        stop: threading.Event,
        on_event: Callable[[str, str], None],
        *,
        isloopback: bool = False,
    ) -> None:
        self.id = ident
        self.name = name
        self.isloopback = isloopback
        self._args = args
        self._stop = stop
        self._on_event = on_event

    def recorder(self, samplerate: int, channels: int = 1) -> _Stream:
        del channels  # o helper já entrega mono
        return _Stream([*self._args, "--rate", str(samplerate)], self._stop, self._on_event)


class _Backend:
    """Retrato dos dispositivos, com os nomes que o código do Windows usa."""

    def __init__(
        self,
        info: dict,
        system_name: str,
        stop: threading.Event,
        on_event: Callable[[str, str, str], None],
    ) -> None:
        def device(ident: str, name: str, source: str, args: list[str]) -> _Device:
            return _Device(
                ident,
                name,
                args,
                stop,
                lambda event, detail: on_event(source, event, detail),
                isloopback=source == "system",
            )

        self.permission = str(info.get("mic_permission", ""))
        self._mics = [
            device(item["id"], item["name"], "mic", ["mic", "--device", item["id"]])
            for item in info["microphones"]
        ]
        chosen = next(
            (item for item in info["microphones"] if item["default"]),
            info["microphones"][0] if info["microphones"] else None,
        )
        # Sem --device: o helper segue a entrada padrão e reinicia quando ela muda.
        self._default_mic = chosen and device(chosen["id"], chosen["name"], "mic", ["mic"])
        self.system = device(SYSTEM_ID, system_name, "system", ["system"])
        # Todo o sistema (padrão) ou só uma saída, quando o usuário escolhe.
        self.loopbacks = [self.system] + [
            device(item["id"], item["name"], "system", ["system", "--device", item["id"]])
            for item in info["outputs"]
        ]

    def all_microphones(self, include_loopback: bool = False) -> list[_Device]:
        return self._mics + (self.loopbacks if include_loopback else [])

    def default_microphone(self) -> _Device | None:
        return self._default_mic


class MacOsAudioCapture(WindowsWasapiCapture):
    def __init__(self, sample_rate: int, locale: Callable[[], str] = lambda: "pt") -> None:
        super().__init__(sample_rate)
        self._locale = locale
        self.live_warning: str | None = None

    def _text(self, key: str) -> str:
        return MESSAGES.get(self._locale(), MESSAGES["pt"])[key]

    @property
    def fail_message(self) -> str:
        return self._text("system_failed")

    def _backend(self) -> _Backend:
        return _Backend(run_helper("list"), self._text("system"), self._stop, self._on_event)

    def _select_loopbacks(self, sc: _Backend, loopback_id: str | None) -> list[_Device]:
        if not loopback_id:
            return [sc.system]
        return [
            item
            for item in sc.loopbacks
            if item.id == loopback_id or names_match(item.name, loopback_id)
        ][:1]

    def _on_event(self, source: str, event: str, detail: str) -> None:
        if event == "denied":
            self.live_warning = self._text("mic_denied")
        elif event == "silent":
            self.live_warning = self._text("system_silent")
        elif event == "fallback":
            self.live_warning = self._text("mic_fallback")
        elif event == "lost":
            log.warning("%s helper lost: %s", source, detail)
            self.live_warning = self._text("mic_lost")
        elif event == "error":
            log.warning("%s helper: %s", source, detail)
            if source == "system":
                self.live_warning = self._text("system_failed")

    def list_devices(self) -> list[dict[str, str]]:
        try:
            sc = self._backend()
        except Exception as exc:
            log.warning("device list failed: %s", exc)
            return []
        return [
            {
                "id": item.id,
                "name": item.name,
                "kind": "loopback" if item.isloopback else "microphone",
                "recommended": "true" if item.id == SYSTEM_ID else "false",
            }
            for item in sc.all_microphones(include_loopback=True)
        ]

    def probe(self) -> dict[str, bool | str]:
        try:
            sc = self._backend()
        except Exception as exc:
            log.warning("probe failed: %s", exc)
            return {
                "microphone": False,
                "loopback": False,
                "supported": False,
                "message": self._text("unavailable"),
            }
        has_mic = bool(sc.all_microphones())
        denied = sc.permission in ("denied", "restricted")
        message = self._text("mic_denied") if denied else "ok" if has_mic else self._text("no_mic")
        return {
            "microphone": has_mic and not denied,
            "loopback": True,
            "supported": has_mic,
            "message": message,
        }

    def start(
        self,
        callback: AudioCallback,
        *,
        microphone_id: str | None = None,
        loopback_id: str | None = None,
        mic_only: bool = False,
    ) -> None:
        self.stop()
        self.live_warning = None
        try:
            permission = self._backend().permission
        except Exception as exc:
            log.warning("helper unavailable: %s", exc)
            self._error = self._text("unavailable")
            return
        if permission in ("denied", "restricted"):
            self._error = self._text("mic_denied")
            return
        super().start(
            callback, microphone_id=microphone_id, loopback_id=loopback_id, mic_only=mic_only
        )

    def stop(self) -> None:
        super().stop()
        self._error = None
