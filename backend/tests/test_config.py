from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.core.config import DEV_DIR_NAME, PRODUCT_DIR_NAME, _appdata_base, default_data_dir, migrate_legacy_dev_data


def _unpackaged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delenv("DROIDNOTE_PACKAGED", raising=False)


def test_dev_data_dir_is_isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    _unpackaged(monkeypatch)
    assert default_data_dir() == tmp_path / DEV_DIR_NAME


def test_packaged_data_dir_is_product(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert default_data_dir() == tmp_path / PRODUCT_DIR_NAME


def test_legacy_shared_folder_moves_to_dev(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    _unpackaged(monkeypatch)
    monkeypatch.setattr(sys, "platform", "win32")  # a mudança de pasta é história só do Windows
    legacy = tmp_path / PRODUCT_DIR_NAME
    legacy.mkdir()
    (legacy / "droidnote.db").write_bytes(b"dev")
    migrate_legacy_dev_data(tmp_path)
    dest = tmp_path / DEV_DIR_NAME
    assert dest.is_dir()
    assert (dest / "droidnote.db").read_bytes() == b"dev"
    assert not legacy.exists()


@pytest.mark.parametrize("data_dir_set", [True, False])
def test_mac_never_renames_the_installed_app_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, data_dir_set: bool
) -> None:
    from app.core.config import get_settings

    base = tmp_path / "base"
    installed = base / PRODUCT_DIR_NAME
    installed.mkdir(parents=True)
    (installed / "droidnote.db").write_bytes(b"keep")
    monkeypatch.setattr("app.core.config._appdata_base", lambda: base)
    monkeypatch.setattr(sys, "platform", "darwin")
    _unpackaged(monkeypatch)
    monkeypatch.setenv("DROIDNOTE_TOKEN", "t")
    monkeypatch.delenv("DROIDNOTE_DATA_DIR", raising=False)
    if data_dir_set:
        monkeypatch.setenv("DROIDNOTE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        assert get_settings().data_dir == (tmp_path / "data" if data_dir_set else base / DEV_DIR_NAME)
    finally:
        get_settings.cache_clear()
    assert (installed / "droidnote.db").read_bytes() == b"keep"


def test_packaged_does_not_steal_legacy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    legacy = tmp_path / PRODUCT_DIR_NAME
    legacy.mkdir()
    (legacy / "droidnote.db").write_bytes(b"keep")
    migrate_legacy_dev_data(tmp_path)
    assert (legacy / "droidnote.db").read_bytes() == b"keep"
    assert not (tmp_path / DEV_DIR_NAME).exists()


def test_packaged_forces_loopback_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    monkeypatch.setenv("DROIDNOTE_HOST", "0.0.0.0")
    monkeypatch.setenv("DROIDNOTE_TOKEN", "loop-token")
    monkeypatch.setattr("app.core.config._is_packaged", lambda: True)
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.host == "127.0.0.1"
    finally:
        get_settings.cache_clear()


def test_env_flag_counts_as_packaged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.core.config._appdata_base", lambda: tmp_path)
    _unpackaged(monkeypatch)
    monkeypatch.setenv("DROIDNOTE_PACKAGED", "1")
    assert default_data_dir() == tmp_path / PRODUCT_DIR_NAME


@pytest.mark.skipif(sys.platform != "darwin", reason="caminho do macOS")
def test_mac_data_lives_in_application_support() -> None:
    assert _appdata_base() == Path.home() / "Library" / "Application Support"
