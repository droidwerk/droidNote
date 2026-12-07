from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from app.core.logging import get_logger

log = get_logger("hardware")

DISK_MARGIN = 1.2
# Mac: zip de 0,2 GB + app extraído de 0,6 GB (Ollama 0.33.3). Windows: o instalador.
OLLAMA_INSTALLER_GB = 0.8 if sys.platform == "darwin" else 1.5
WHISPER_DOWNLOAD_GB: dict[str, float] = {
    "tiny": 0.08,
    "base": 0.15,
    "small": 0.5,
    "medium": 1.5,
    "large-v3": 3.1,
    "large-v3-turbo": 1.6,
    "distil-large-v3": 1.5,
}
OLLAMA_DOWNLOAD_GB: dict[str, float] = {
    "gemma4:e2b": 4.6,
    "gemma4:e4b": 6.6,
    "gemma4:12b": 7.7,
    "gemma4:26b": 16.0,
    "qwen3.6:35b-a3b": 23.0,
    "qwen2.5:3b": 2.0,
    "qwen3:4b": 2.5,
    "qwen3:8b": 5.2,
    "llama3.1:8b": 4.9,
    "gemma3:12b": 8.1,
}
VRAM_TURBO_GB = 6.0
# Hipótese até o gate G2 medir: abaixo disso o modelo sugerido já é o leve.
ADVISOR_MIN_RAM_GB = 16.0


def advisor_heavy(ram_gb: float, vram: float) -> bool:
    """Modelo local ao lado da transcrição ao vivo pesa neste PC. RAM desconhecida (0) não avisa.

    Julga a placa pela VRAM do nvidia-smi (0 = sem NVIDIA), não pelo cuBLAS do Whisper: o Ollama
    traz o próprio CUDA e roda na placa mesmo com o Whisper na CPU.
    """
    return vram < VRAM_TURBO_GB or (0 < ram_gb < ADVISOR_MIN_RAM_GB)


def total_ram_gb() -> float:
    """RAM total da máquina, em GB. Zero quando não é possível descobrir."""
    return _windows_ram_gb(available=False) if os.name == "nt" else _posix_ram_gb()


def available_ram_gb() -> float:
    """RAM livre agora. Zero quando não é possível descobrir."""
    if sys.platform == "darwin":
        return _mac_available_ram_gb()
    return _windows_ram_gb(available=True) if os.name == "nt" else _posix_ram_gb()


def _posix_ram_gb() -> float:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        return 0.0
    return pages * page_size / 1024**3


def _mac_output(command: list[str]) -> str:
    try:
        completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _mac_available_ram_gb() -> float:
    """Páginas que o macOS entrega sem swap: livres, inativas e especulativas."""
    text = _mac_output(["/usr/bin/vm_stat"])
    page = re.search(r"page size of (\d+) bytes", text)
    if page is None:
        return 0.0
    counts = dict(re.findall(r"^Pages ([a-z]+):\s+(\d+)\.", text, re.MULTILINE))
    pages = sum(int(counts.get(name, 0)) for name in ("free", "inactive", "speculative"))
    return pages * int(page.group(1)) / 1024**3


def _apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _windows_ram_gb(*, available: bool) -> float:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0.0
    value = status.ullAvailPhys if available else status.ullTotalPhys
    return value / 1024**3


def free_disk_gb(path: Path | None = None) -> float:
    """Espaço livre no volume de `path`, em GB. Zero se não der para medir."""
    target = Path(path) if path else Path.cwd()
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        target = Path(target.anchor) if target.anchor else Path.cwd()
    if os.name == "nt":
        return _windows_free_disk_gb(target)
    try:
        return shutil.disk_usage(target).free / 1024**3
    except OSError:
        return 0.0


def _windows_free_disk_gb(path: Path) -> float:
    free = ctypes.c_ulonglong(0)
    ok = ctypes.windll.kernel32.GetDiskFreeSpaceExW(
        str(path),
        None,
        None,
        ctypes.byref(free),
    )
    if not ok:
        return 0.0
    return free.value / 1024**3


def gpu_name() -> str:
    """Nome da GPU: o chip no Apple Silicon, senão a primeira NVIDIA. Vazio sem nenhuma."""
    if _apple_silicon():
        return _mac_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"])
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    lines = (completed.stdout or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def vram_gb() -> float:
    """Memória que a GPU usa, em GB: fatia da memória unificada no Apple Silicon, senão a
    VRAM da primeira NVIDIA. Zero sem GPU (Mac Intel: o Ollama roda na CPU)."""
    if _apple_silicon():
        # Limite padrão do Metal (o mesmo que o Ollama respeita): 2/3 da RAM, 3/4 acima de 36 GB.
        total = total_ram_gb()
        return total * (0.75 if total > 36 else 2 / 3)
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    if completed.returncode != 0:
        return 0.0
    line = (completed.stdout or "").strip().splitlines()
    if not line:
        return 0.0
    try:
        return float(line[0].strip()) / 1024.0
    except ValueError:
        return 0.0


def estimate_download_gb(
    *,
    whisper_id: str | None,
    note_id: str | None,
    need_installer: bool,
    whisper_installed: bool,
    note_installed: bool,
) -> float:
    total = 0.0
    if need_installer:
        total += OLLAMA_INSTALLER_GB
    if whisper_id and not whisper_installed:
        total += WHISPER_DOWNLOAD_GB.get(whisper_id, 2.0)
    if note_id and not note_installed:
        total += OLLAMA_DOWNLOAD_GB.get(note_id, 5.0)
    return total


def required_disk_gb(download_gb: float) -> float:
    return download_gb * DISK_MARGIN


def disk_has_room(path: Path, download_gb: float) -> tuple[bool, float, float]:
    """(ok, livre, necessário com margem). Sem medida (livre=0) não bloqueia."""
    needed = required_disk_gb(download_gb)
    free = free_disk_gb(path)
    if download_gb <= 0:
        return True, free, needed
    if free <= 0:
        return True, free, needed
    return free >= needed, free, needed


# Pesos que cabem na placa de vídeo rodam 10× mais rápido do que os que transbordam para a RAM
# (medido: gemma4 9,6 GB numa placa de 8 GB = 3 tokens/s). Folga para o contexto da conversa.
VRAM_HEADROOM_GB = 1.2
# Do menor para o maior: a escolha por VRAM pega o maior que cabe.
DENSE_NOTE_MODELS = ("gemma4:e2b", "gemma4:e4b", "gemma4:12b")


def suggest_note_model(ram_gb: float | None = None, *, vram: float | None = None) -> str:
    """Modelo local de nota que a máquina aguenta sem travar.

    Sem placa de vídeo, manda a RAM (MoE 26B/35B com 3–4B ativos é rápido na CPU, mas o modelo
    inteiro precisa caber). Com placa, o modelo denso tem que caber na VRAM — senão fica lento demais.
    """
    ram = available_ram_gb() if ram_gb is None else ram_gb
    if ram >= 32:
        by_ram = "qwen3.6:35b-a3b"
    elif ram >= 24:
        by_ram = "gemma4:26b"
    elif ram >= 16:
        by_ram = "gemma4:12b"
    elif ram >= 8:
        by_ram = "gemma4:e4b"
    elif ram > 0:
        by_ram = "gemma4:e2b"
    else:
        by_ram = "gemma4:e4b"
    gpu = vram_gb() if vram is None else vram
    if gpu <= 0 or by_ram not in DENSE_NOTE_MODELS:
        return by_ram
    fits = [name for name in DENSE_NOTE_MODELS if OLLAMA_DOWNLOAD_GB[name] + VRAM_HEADROOM_GB <= gpu]
    if not fits:
        return DENSE_NOTE_MODELS[0]
    best = fits[-1]
    return best if DENSE_NOTE_MODELS.index(best) < DENSE_NOTE_MODELS.index(by_ram) else by_ram


def suggest_whisper_model(
    ram_gb: float | None = None,
    *,
    cuda: bool | None = None,
    vram: float | None = None,
) -> str:
    del ram_gb
    has_gpu = cuda_usable() if cuda is None else cuda
    if not has_gpu:
        return "small"
    vram_val = vram_gb() if vram is None else vram
    if vram_val >= VRAM_TURBO_GB:
        return "large-v3-turbo"
    return "small"


def cuda_usable() -> bool:
    try:
        from app.infrastructure.asr.whisper_engine import _cuda_usable

        return _cuda_usable()
    except Exception:
        return False
