from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.infrastructure.llm import ollama_manager
from app.infrastructure.llm.ollama_manager import list_disk_ollama_models, verify_sha256


def test_verify_sha256_accepts_matching_digest(tmp_path: Path) -> None:
    path = tmp_path / "OllamaSetup.exe"
    payload = b"droidnote-ollama"
    path.write_bytes(payload)
    verify_sha256(path, hashlib.sha256(payload).hexdigest())


def test_verify_sha256_rejects_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "OllamaSetup.exe"
    path.write_bytes(b"droidnote-ollama")
    with pytest.raises(RuntimeError, match="adulterado"):
        verify_sha256(path, "00" * 32)


def test_list_disk_ollama_models_reads_manifests(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "models"
    manifest = root / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "8b"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OLLAMA_MODELS", str(root))
    monkeypatch.setattr("app.infrastructure.llm.ollama_manager.Path.home", lambda: tmp_path / "empty-home")
    assert "qwen3:8b" in list_disk_ollama_models()


async def test_catalog_tag_counts_as_installed_when_latest_has_the_same_weights(tmp_path: Path, monkeypatch) -> None:
    from app.infrastructure.llm.ollama_manager import find_installed_aliases, local_model_digests

    root = tmp_path / "models"
    manifest = root / "manifests" / "registry.ollama.ai" / "library" / "gemma4" / "latest"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:aaa"},'
        ' {"mediaType": "application/vnd.ollama.image.license", "digest": "sha256:lic"}]}',
        encoding="utf-8",
    )
    monkeypatch.setenv("OLLAMA_MODELS", str(root))
    monkeypatch.setattr("app.infrastructure.llm.ollama_manager.Path.home", lambda: tmp_path / "empty-home")
    assert local_model_digests() == {"gemma4:latest": "sha256:aaa"}

    asked: list[str] = []

    async def remote(model_id: str) -> str | None:
        asked.append(model_id)
        return {"gemma4:e4b": "sha256:aaa", "gemma4:12b": "sha256:bbb"}.get(model_id)

    aliases = await find_installed_aliases(
        ["gemma4:e4b", "gemma4:12b", "qwen3:8b"], {"gemma4:latest"}, remote_digest=remote
    )
    assert aliases == {"gemma4:e4b": "gemma4:latest"}
    # Família sem nada instalado não gera consulta ao registro.
    assert asked == ["gemma4:e4b", "gemma4:12b"]


def test_mac_finds_ollama_inside_the_app_without_path(tmp_path: Path, monkeypatch) -> None:
    binary = tmp_path / "Ollama.app" / "Contents" / "Resources" / "ollama"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"bin")
    monkeypatch.setattr(ollama_manager.sys, "platform", "darwin")
    monkeypatch.setattr(ollama_manager.shutil, "which", lambda _name: None)
    monkeypatch.setattr(ollama_manager, "_mac_app_dirs", lambda: (tmp_path, tmp_path / "home"))
    assert ollama_manager.OllamaManager("http://127.0.0.1:1", "m").find_binary() == str(binary)


@pytest.mark.parametrize("tampered", ["digest", "signature", None])
def test_mac_install_only_moves_a_verified_app(tmp_path: Path, monkeypatch, tampered) -> None:
    payload = b"zip"
    apps = tmp_path / "Applications"
    apps.mkdir()

    def run(command, **_kwargs):
        if command[0].endswith("ditto"):
            (Path(command[-1]) / "Ollama.app").mkdir(parents=True)
        else:
            assert ollama_manager.OLLAMA_MAC_TEAM_ID in command[-2]
        return subprocess.CompletedProcess(command, 1 if tampered == "signature" else 0)

    expected = "00" * 32 if tampered == "digest" else hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(ollama_manager, "OLLAMA_MAC_SHA256", expected)
    monkeypatch.setattr(ollama_manager, "_download", lambda _url, dest: dest.write_bytes(payload))
    monkeypatch.setattr(ollama_manager.subprocess, "run", run)
    monkeypatch.setattr(ollama_manager, "_mac_app_dirs", lambda: (apps, tmp_path / "home"))
    manager = ollama_manager.OllamaManager("http://127.0.0.1:1", "m")
    if tampered:
        with pytest.raises(RuntimeError, match="adulterado"):
            manager._install_mac()
    else:
        manager._install_mac()
    assert (apps / "Ollama.app").exists() is (tampered is None)


@pytest.mark.skipif(sys.platform != "darwin", reason="codesign só existe no macOS")
def test_real_codesign_rejects_an_app_from_another_signer(tmp_path: Path) -> None:
    app = tmp_path / "Ollama.app"
    binary = app / "Contents" / "MacOS" / "Ollama"
    binary.parent.mkdir(parents=True)
    shutil.copy("/usr/bin/true", binary)
    with pytest.raises(RuntimeError, match="adulterado"):
        ollama_manager.verify_mac_signature(app)


@pytest.mark.parametrize("valid", [True, False])
def test_mac_serve_checks_the_app_signature_before_running(tmp_path: Path, monkeypatch, valid) -> None:
    binary = tmp_path / "Ollama.app" / "Contents" / "Resources" / "ollama"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"bin")
    link = tmp_path / "ollama"
    link.symlink_to(binary)
    checked: list[Path] = []
    launched: list[str] = []

    def verify(app: Path) -> None:
        checked.append(app)
        if not valid:
            raise RuntimeError("adulterado")

    monkeypatch.setattr(ollama_manager.sys, "platform", "darwin")
    monkeypatch.setattr(ollama_manager, "verify_mac_signature", verify)
    monkeypatch.setattr(ollama_manager.subprocess, "Popen", lambda command, **_kw: launched.append(command[0]))
    manager = ollama_manager.OllamaManager("http://127.0.0.1:1", "m")
    if valid:
        manager._serve(str(link))
    else:
        with pytest.raises(RuntimeError, match="adulterado"):
            manager._serve(str(link))
    assert checked == [(tmp_path / "Ollama.app").resolve()]
    assert launched == ([str(binary.resolve())] if valid else [])
