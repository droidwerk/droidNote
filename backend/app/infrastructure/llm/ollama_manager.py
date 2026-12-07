from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx

from app.application.prompts import SYSTEM_PROMPT
from app.core.distribution import (
    OLLAMA_MAC_SHA256,
    OLLAMA_MAC_TEAM_ID,
    OLLAMA_MAC_URL,
    OLLAMA_SETUP_SHA256,
    OLLAMA_SETUP_URL,
    OLLAMA_SETUP_VERSION,
)
from app.core.logging import get_logger
from app.core.net_tls import ssl_verify
from app.core.user_errors import explain
from app.domain.models import SetupComponentStatus

log = get_logger("ollama")

# Modelos locais que seguem instrução e devolvem JSON válido de forma confiável.
# Ordenado do mais recomendado para o mais leve.
# Ids conferidos em ollama.com/library (tags e tamanhos de download) em 29/10/2026.
OLLAMA_CATALOG: tuple[tuple[str, str], ...] = (
    ("gemma4:12b", "Gemma 4 12B — recomendado, melhor português (~10 GB de RAM)"),
    ("gemma4:26b", "Gemma 4 26B MoE — rápido e preciso (~20 GB de RAM)"),
    ("qwen3.6:35b-a3b", "Qwen 3.6 35B MoE — o mais capaz (~28 GB de RAM)"),
    ("gemma4:e4b", "Gemma 4 E4B — para 8 GB de RAM"),
    ("gemma4:e2b", "Gemma 4 E2B — o mais leve (~5 GB de RAM)"),
    ("qwen3:8b", "Qwen3 8B — JSON confiável (~6 GB de RAM)"),
    ("gemma3:12b", "Gemma 3 12B — geração anterior (~9 GB)"),
    ("llama3.1:8b", "Llama 3.1 8B — alternativa madura (~6 GB)"),
    ("qwen3:4b", "Qwen3 4B — para máquinas modestas (~4 GB)"),
    ("qwen2.5:3b", "Qwen2.5 3B — mais leve, notas mais pobres (~3 GB)"),
)


MAX_OUTPUT_TOKENS = 3072
MIN_CONTEXT = 8192
MAX_CONTEXT = 32768
# Português e inglês ficam perto de 3 caracteres por token nos tokenizadores atuais.
CHARS_PER_TOKEN = 3.0


def context_window(chars: int) -> int:
    """Janela de contexto que cabe o pedido inteiro mais a resposta, arredondada para cima em 2048."""
    needed = int(chars / CHARS_PER_TOKEN * 1.15) + MAX_OUTPUT_TOKENS
    rounded = ((needed + 2047) // 2048) * 2048
    return max(MIN_CONTEXT, min(MAX_CONTEXT, rounded))


# Até o primeiro token: carregar o modelo e avaliar a transcrição inteira (lento na CPU).
FIRST_TOKEN_TIMEOUT_S = 900.0
# Entre tokens: sem nada por este tempo, o modelo travou.
STALL_TIMEOUT_S = 45.0  # igual ao vigia do chat (app.application.chat.STREAM_STALL_S)


class OllamaManager:
    def __init__(self, base_url: str, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.component = SetupComponentStatus()
        # Modelo -> le imagens? ("vision" em /api/show). Consultado uma vez por modelo.
        self._vision: dict[str, bool] = {}

    async def supports_images(self) -> bool:
        """True quando o modelo atual enxerga imagens (Ollama lista "vision" nas capacidades)."""
        cached = self._vision.get(self.model)
        if cached is not None:
            return cached
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(f"{self.base_url}/api/show", json={"model": self.model})
                response.raise_for_status()
                capabilities = response.json().get("capabilities") or []
        except (httpx.HTTPError, ValueError):
            return False
        found = "vision" in [str(item).lower() for item in capabilities]
        self._vision[self.model] = found
        return found

    def set_model(self, model: str) -> None:
        self.model = model

    async def is_server_up(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def list_models(self) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        seen: set[str] = set()
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError:
            payload = {"models": []}
        for item in payload.get("models") or []:
            name = str(item.get("name") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            size = item.get("size")
            detail = _format_bytes(size) if isinstance(size, int) else ""
            rows.append({"id": name, "label": name, "detail": detail})
        for name in list_disk_ollama_models():
            if name in seen:
                continue
            seen.add(name)
            rows.append({"id": name, "label": name, "detail": ""})
        return rows

    async def has_model(self) -> bool:
        models = await self.list_models()
        names = {item["id"] for item in models}
        return self.model in names or any(name.startswith(self.model) for name in names)

    def find_binary(self) -> str | None:
        found = shutil.which("ollama")
        if found:
            return found
        if sys.platform == "darwin":
            # App aberto pelo Finder tem PATH mínimo: nem o Homebrew aparece no which.
            candidates = [
                *(root / "Ollama.app" / "Contents" / "Resources" / "ollama" for root in _mac_app_dirs()),
                Path("/usr/local/bin/ollama"),
                Path("/opt/homebrew/bin/ollama"),
            ]
        else:
            candidates = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
                Path(os.environ.get("ProgramFiles", "C:\\Program Files")) / "Ollama" / "ollama.exe",
            ]
        for path in candidates:
            if path.is_file():
                return str(path)
        return None

    async def status_component(self) -> SetupComponentStatus:
        if await self.is_server_up() and await self.has_model():
            self.component = SetupComponentStatus(status="ready", progress=100, message="Ollama pronto")
            return self.component
        if await self.is_server_up():
            self.component = SetupComponentStatus(
                status="missing",
                progress=40,
                message=f"Servidor no ar; modelo {self.model} ainda não baixado",
            )
            return self.component
        if self.find_binary():
            self.component = SetupComponentStatus(
                status="missing",
                progress=20,
                message="Ollama instalado, servidor parado",
            )
            return self.component
        if self.component.status in {"downloading", "installing"}:
            return self.component
        self.component = SetupComponentStatus(status="missing", progress=0, message="Ollama não encontrado")
        return self.component

    async def ensure_ready(self, on_progress: Callable[[int, str], None] | None = None) -> None:
        def report(progress: int, message: str) -> None:
            self.component = SetupComponentStatus(
                status="installing" if progress < 100 else "ready",
                progress=progress,
                message=message,
            )
            if on_progress:
                on_progress(progress, message)

        if await self.is_server_up() and await self.has_model():
            report(100, "Ollama pronto")
            return

        binary = self.find_binary()
        if binary is None:
            report(5, "Baixando o instalador do Ollama")
            await asyncio.to_thread(self._install_mac if sys.platform == "darwin" else self._install_windows)
            binary = self.find_binary()
            if binary is None:
                self.component = SetupComponentStatus(
                    status="error",
                    progress=0,
                    message=explain(
                        "O instalador do Ollama rodou, mas o programa não apareceu neste PC.",
                        severe=True,
                        app_will="O DroidNote não tenta executar um segundo instalador agora.",
                        user_can="Baixe em https://ollama.com/download, instale e toque em Tentar de novo.",
                    ),
                )
                raise RuntimeError(self.component.message)

        if not await self.is_server_up():
            report(35, "Iniciando o servidor Ollama")
            await asyncio.to_thread(self._serve, binary)
            for _ in range(30):
                if await self.is_server_up():
                    break
                await asyncio.sleep(0.5)

        if not await self.is_server_up():
            self.component = SetupComponentStatus(
                status="error",
                progress=0,
                message=explain(
                    "O Ollama está instalado, mas o servidor local não respondeu.",
                    severe=True,
                    app_will="O DroidNote não gera notas até o servidor subir.",
                    user_can=(
                        "Abra o app Ollama na pasta Aplicativos ou toque em Tentar de novo. Se um firewall ou antivírus bloqueou a porta, permita o Ollama."
                        if sys.platform == "darwin"
                        else "Abra o Ollama pelo menu Iniciar ou toque em Tentar de novo. Se um antivírus bloqueou a porta, permita o ollama.exe."
                    ),
                ),
            )
            raise RuntimeError(self.component.message)

        if not await self.has_model():
            report(50, f"Baixando modelo {self.model}")
            await self._pull(on_progress=report)

        report(100, "Ollama pronto")

    def build_payload(
        self,
        prompt: str,
        *,
        stream: bool,
        format_json: bool = True,
        system: str | None = None,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": self.model,
            "system": system or SYSTEM_PROMPT,
            "prompt": prompt,
            "stream": stream,
            "options": {
                "temperature": 0,
                # Teto de saída: modelo pequeno em loop não fica 3 minutos repetindo JSON até o timeout.
                "num_predict": max_tokens or MAX_OUTPUT_TOKENS,
                # Janela de contexto do tamanho do pedido. Sem isso o Ollama abre a janela máxima do
                # modelo (131k no Gemma 4): o cache de atenção enche a placa de vídeo e a geração cai
                # de 69 para 3 tokens/s (medido numa RTX de 8 GB).
                "num_ctx": context_window(len(prompt) + len(system or SYSTEM_PROMPT)),
            },
        }
        if format_json:
            payload["format"] = "json"
        if images:
            payload["images"] = [base64.b64encode(item).decode("ascii") for item in images]
        payload["think"] = False
        return payload

    async def generate_json(self, prompt: str, *, system: str | None = None, max_tokens: int | None = None) -> str:
        # Em streaming: um modelo lento mas vivo (3 tokens/s numa placa pequena) termina a ata em vez
        # de morrer no timeout de leitura; o que cai é só o modelo que para de responder.
        return await self._stream(
            prompt, lambda _token: None, format_json=True, system=system, max_tokens=max_tokens
        )

    async def generate_json_stream(
        self,
        prompt: str,
        on_token: Callable[[str], None],
        *,
        system: str | None = None,
    ) -> str:
        return await self._stream(prompt, on_token, format_json=True, system=system)

    async def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        async with httpx.AsyncClient(timeout=180.0) as client:
            response = await client.post(
                f"{self.base_url}/api/generate",
                json=self.build_payload(
                    prompt, stream=False, format_json=False, system=system, images=images, max_tokens=max_tokens
                ),
            )
            response.raise_for_status()
            return str(response.json().get("response") or "")

    async def generate_text_stream(
        self,
        prompt: str,
        on_token: Callable[[str], None],
        *,
        system: str | None = None,
        images: Sequence[bytes] | None = None,
    ) -> str:
        return await self._stream(prompt, on_token, format_json=False, system=system, images=images)

    async def _stream(
        self,
        prompt: str,
        on_token: Callable[[str], None],
        *,
        format_json: bool,
        system: str | None,
        images: Sequence[bytes] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        chunks: list[str] = []
        # O primeiro token pode demorar minutos (carregar o modelo e ler a transcrição inteira na CPU);
        # depois disso, silêncio longo é modelo travado. Os dois prazos são diferentes.
        timeout = httpx.Timeout(connect=10.0, read=None, write=30.0, pool=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/api/generate",
                json=self.build_payload(
                    prompt, stream=True, format_json=format_json, system=system, images=images, max_tokens=max_tokens
                ),
            ) as response:
                response.raise_for_status()
                lines = response.aiter_lines().__aiter__()
                while True:
                    limit = STALL_TIMEOUT_S if chunks else FIRST_TOKEN_TIMEOUT_S
                    try:
                        line = await asyncio.wait_for(lines.__anext__(), timeout=limit)
                    except StopAsyncIteration:
                        break
                    except TimeoutError as exc:
                        raise httpx.ReadTimeout(f"ollama silent for {limit:.0f}s") from exc
                    if not line:
                        continue
                    payload = json.loads(line)
                    token = str(payload.get("response") or "")
                    if token:
                        chunks.append(token)
                        on_token(token)
        return "".join(chunks)

    def _install_windows(self) -> None:
        self.component = SetupComponentStatus(
            status="downloading",
            progress=10,
            message="Baixando o Ollama",
        )
        installer: Path | None = None
        try:
            installer = Path(tempfile.gettempdir()) / f"DroidNote-OllamaSetup-{OLLAMA_SETUP_VERSION}.exe"
            _download(OLLAMA_SETUP_URL, installer)
            verify_sha256(installer, OLLAMA_SETUP_SHA256)
            self.component = SetupComponentStatus(
                status="installing",
                progress=25,
                message="Instalando o Ollama",
            )
            completed = subprocess.run(
                [str(installer), "/VERYSILENT", "/NORESTART"],
                check=False,
                capture_output=True,
                timeout=600,
            )
            if completed.returncode != 0:
                log.error("ollama installer failed code=%s", completed.returncode)
                raise RuntimeError(
                    explain(
                        "A instalação silenciosa do Ollama falhou.",
                        severe=True,
                        app_will="Nenhum motor de notas extra foi ligado.",
                        user_can="Baixe em https://ollama.com/download, instale e toque em Tentar de novo.",
                    )
                )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                explain(
                    "A instalação do Ollama demorou demais.",
                    severe=True,
                    app_will="O DroidNote interrompeu a espera e apagou o instalador temporário.",
                    user_can="Verifique a internet e tente de novo.",
                )
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(
                explain(
                    "Não deu para baixar o Ollama (rede, proxy ou GitHub bloqueado).",
                    severe=True,
                    app_will="Nenhum instalador foi executado.",
                    user_can="Verifique VPN/firewall ou baixe em https://ollama.com/download.",
                )
            ) from exc
        finally:
            if installer is not None:
                installer.unlink(missing_ok=True)

    def _install_mac(self) -> None:
        self.component = SetupComponentStatus(status="downloading", progress=10, message="Baixando o Ollama")
        failed = explain(
            "A instalação automática do Ollama falhou.",
            severe=True,
            app_will="Nenhum motor de notas extra foi ligado.",
            user_can="Baixe em https://ollama.com/download, arraste para Aplicativos e toque em Tentar de novo.",
        )
        try:
            # Pasta nova e só deste usuário: ninguém troca o arquivo entre a conferência e o uso.
            with tempfile.TemporaryDirectory(prefix="DroidNote-Ollama-") as work:
                archive = Path(work) / "Ollama-darwin.zip"
                _download(OLLAMA_MAC_URL, archive)
                verify_sha256(archive, OLLAMA_MAC_SHA256)
                self.component = SetupComponentStatus(
                    status="installing", progress=25, message="Instalando o Ollama"
                )
                unpacked = Path(work) / "app"
                # ditto preserva os links simbólicos e atributos que a assinatura cobre.
                subprocess.run(
                    ["/usr/bin/ditto", "-x", "-k", str(archive), str(unpacked)],
                    check=True, capture_output=True, timeout=600,
                )
                app = unpacked / "Ollama.app"
                verify_mac_signature(app)
                _move_to_applications(app)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(failed) from exc
        except (subprocess.CalledProcessError, OSError) as exc:
            log.error("ollama mac install failed error=%s", exc)
            raise RuntimeError(failed) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(
                explain(
                    "Não deu para baixar o Ollama (rede, proxy ou GitHub bloqueado).",
                    severe=True,
                    app_will="Nada foi instalado.",
                    user_can="Verifique VPN/firewall ou baixe em https://ollama.com/download.",
                )
            ) from exc

    def _serve(self, binary: str) -> None:
        if sys.platform == "darwin":
            # /usr/local/bin/ollama costuma ser um link para dentro do app: vale o destino, e é
            # ele que roda. App adulterado depois de instalado não é executado.
            resolved = Path(binary).resolve()
            app = next((item for item in resolved.parents if item.name.lower() == "ollama.app"), None)
            if app is not None:
                verify_mac_signature(app)
                binary = str(resolved)
        subprocess.Popen(
            [binary, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Mac: fora do grupo do backend, como no Windows o servidor sobrevive ao app.
            start_new_session=sys.platform == "darwin",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    async def _pull(self, on_progress: Callable[[int, str], None] | None = None) -> None:
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/api/pull",
                json={"name": self.model, "stream": True},
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    payload = json.loads(line)
                    total = int(payload.get("total") or 0)
                    completed = int(payload.get("completed") or 0)
                    if total:
                        pct = 50 + int(45 * (completed / total))
                        if on_progress:
                            on_progress(min(pct, 95), f"Baixando {self.model}")
        if not await self.has_model():
            raise RuntimeError(
                explain(
                    f"Não deu para terminar o download do modelo {self.model}.",
                    severe=True,
                    app_will="O DroidNote não trata o arquivo incompleto como válido.",
                    user_can="Tente de novo com internet estável. Se o disco encheu, libere espaço.",
                )
            )


REGISTRY = "https://registry.ollama.ai/v2/library"
MANIFEST_ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"
_remote_digest_cache: dict[str, str | None] = {}


def _model_layer_digest(manifest: dict) -> str | None:
    """Digest da camada de pesos (a grande): é ela que diz se dois nomes são o mesmo modelo."""
    for layer in manifest.get("layers") or []:
        if str(layer.get("mediaType") or "").endswith(".model"):
            return str(layer.get("digest") or "") or None
    return None


def local_model_digests() -> dict[str, str]:
    """name:tag → digest dos pesos, lido dos manifests que o Ollama guarda em disco."""
    found: dict[str, str] = {}
    for models_root in _ollama_models_roots():
        manifests = models_root / "manifests"
        if not manifests.is_dir():
            continue
        try:
            files = list(manifests.rglob("*"))
        except OSError:
            continue
        for path in files:
            if not path.is_file():
                continue
            try:
                parts = path.relative_to(manifests).parts
                manifest = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if len(parts) < 2 or not isinstance(manifest, dict):
                continue
            digest = _model_layer_digest(manifest)
            if digest:
                found[f"{parts[-2]}:{parts[-1]}"] = digest
    return found


async def remote_model_digest(model_id: str) -> str | None:
    """Digest dos pesos de um nome do catálogo, pelo manifest do registro (1 KB). Falha de rede → None."""
    if model_id in _remote_digest_cache:
        return _remote_digest_cache[model_id]
    name, _, tag = model_id.partition(":")
    digest: str | None = None
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            response = await client.get(
                f"{REGISTRY}/{name}/manifests/{tag or 'latest'}", headers={"Accept": MANIFEST_ACCEPT}
            )
            if response.status_code == 200:
                digest = _model_layer_digest(response.json())
    except (httpx.HTTPError, ValueError):
        digest = None
    _remote_digest_cache[model_id] = digest
    return digest


async def find_installed_aliases(
    catalog_ids: list[str],
    installed: set[str],
    local_digests: dict[str, str] | None = None,
    remote_digest=remote_model_digest,
) -> dict[str, str]:
    """catálogo → nome instalado com os mesmos pesos (ex.: gemma4:e4b → gemma4:latest).

    Só consulta o registro para famílias que têm algum modelo instalado sob outra tag; sem
    rede, nada muda e o item continua como "será baixado".
    """
    digests = local_model_digests() if local_digests is None else local_digests
    by_digest = {digest: name for name, digest in digests.items()}
    families = {name.partition(":")[0] for name in installed}
    wanted = [
        model_id
        for model_id in catalog_ids
        if model_id not in installed and model_id.partition(":")[0] in families
    ]
    # Consultas em paralelo: sem internet, o custo é um timeout, não um por modelo.
    results = await asyncio.gather(*(remote_digest(model_id) for model_id in wanted), return_exceptions=True)
    out: dict[str, str] = {}
    for model_id, digest in zip(wanted, results):
        if isinstance(digest, str) and digest in by_digest:
            out[model_id] = by_digest[digest]
    return out


def list_disk_ollama_models() -> list[str]:
    found: set[str] = set()
    for models_root in _ollama_models_roots():
        manifests = models_root / "manifests"
        if not manifests.is_dir():
            continue
        try:
            files = manifests.rglob("*")
        except OSError:
            continue
        for path in files:
            if not path.is_file():
                continue
            try:
                parts = path.relative_to(manifests).parts
            except ValueError:
                continue
            if len(parts) < 2:
                continue
            name, tag = parts[-2], parts[-1]
            if not name or not tag or name.startswith(".") or tag.startswith("."):
                continue
            found.add(f"{name}:{tag}")
    return sorted(found)


def _ollama_models_roots() -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        key = str(path).lower()
        if key in seen:
            return
        seen.add(key)
        roots.append(path)

    env = os.environ.get("OLLAMA_MODELS")
    if env:
        add(Path(env))
    add(Path.home() / ".ollama" / "models")
    return roots


def verify_sha256(path: Path, expected: str) -> None:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual.lower() != expected.lower():
        raise RuntimeError(
            explain(
                "O arquivo do Ollama veio corrompido ou adulterado.",
                severe=True,
                app_will="O DroidNote não executou o instalador.",
                user_can="Tente de novo. Se repetir, baixe em ollama.com e volte ao aplicativo.",
            )
        )


def _mac_app_dirs() -> tuple[Path, Path]:
    return Path("/Applications"), Path.home() / "Applications"


def verify_mac_signature(app: Path) -> None:
    """Assinatura íntegra e emitida pela Apple para o time do Ollama, não por qualquer um."""
    requirement = f'=anchor apple generic and certificate leaf[subject.OU] = "{OLLAMA_MAC_TEAM_ID}"'
    completed = subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", requirement, str(app)],
        check=False, capture_output=True, timeout=300,
    )
    if completed.returncode != 0:
        log.error("ollama signature rejected code=%s", completed.returncode)
        raise RuntimeError(
            explain(
                "O arquivo do Ollama veio corrompido ou adulterado.",
                severe=True,
                app_will="O DroidNote não instalou nem executou o aplicativo.",
                user_can="Tente de novo. Se repetir, baixe em ollama.com e volte ao aplicativo.",
            )
        )


def _move_to_applications(app: Path) -> Path:
    """/Applications, ou ~/Applications sem permissão de administrador. Nunca sobrescreve."""
    system, personal = _mac_app_dirs()
    personal.mkdir(parents=True, exist_ok=True)
    for root in (system, personal):
        target = root / app.name
        if os.access(root, os.W_OK) and not target.exists():
            shutil.move(str(app), str(target))
            return target
    raise OSError("sem pasta de Aplicativos livre para o Ollama")


def _download(url: str, dest: Path) -> None:
    timeout = httpx.Timeout(30.0, read=600.0)
    with httpx.Client(timeout=timeout, follow_redirects=True, verify=ssl_verify()) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            with dest.open("wb") as handle:
                for chunk in response.iter_bytes(1024 * 1024):
                    handle.write(chunk)


def _format_bytes(size: int) -> str:
    if size <= 0:
        return ""
    value = float(size)
    units = ("B", "KB", "MB", "GB")
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    unit = units[index]
    if unit in {"B", "KB"}:
        return f"{int(value)} {unit}"
    return f"{value:.1f} {unit}"
