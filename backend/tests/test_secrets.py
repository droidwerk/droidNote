from __future__ import annotations

import sys
import uuid

import pytest

from app.core import secrets

# Referências reais, guardadas antes de o conftest trocar o Keychain por um dicionário.
from app.core.secrets import _keychain_delete, _keychain_get, _keychain_set, protect_setting, unprotect_setting


def test_protect_setting_roundtrip() -> None:
    stored = protect_setting("asr_api_key", "sk-live-secret-key")
    assert stored != "sk-live-secret-key"
    assert "sk-live-secret-key" not in stored
    assert secrets.is_protected(stored)
    assert unprotect_setting("asr_api_key", stored) == "sk-live-secret-key"


def test_protect_setting_ignores_plain_keys() -> None:
    assert protect_setting("language", "pt") == "pt"


def test_unprotect_migrates_legacy_plaintext() -> None:
    assert unprotect_setting("asr_api_key", "sk-legacy") == "sk-legacy"


def test_mac_stores_only_a_reference_and_clearing_deletes_the_item(monkeypatch, fake_keychain) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    first = protect_setting("asr_api_key", "sk-one", scope="/a.db")
    other = protect_setting("asr_api_key", "sk-two", scope="/b.db")
    assert first.startswith(secrets.KEYCHAIN_PREFIX) and first != other
    assert unprotect_setting("asr_api_key", first) == "sk-one"
    assert protect_setting("asr_api_key", "", scope="/a.db") == ""
    assert unprotect_setting("asr_api_key", first) == ""
    assert unprotect_setting("asr_api_key", other) == "sk-two"


@pytest.mark.skipif(sys.platform != "darwin", reason="Keychain só existe no macOS")
def test_real_keychain_roundtrip_leaves_nothing_behind(monkeypatch) -> None:
    monkeypatch.setattr(secrets, "KEYCHAIN_SERVICE", f"app.droidnote.test.{uuid.uuid4().hex}")
    try:
        assert _keychain_get("acc") is None
        _keychain_set("acc", "primeiro".encode())
        _keychain_set("acc", "segundo ção".encode())
        assert _keychain_get("acc") == "segundo ção".encode()
    finally:
        _keychain_delete("acc")
    assert _keychain_get("acc") is None


async def test_keychain_failure_during_migration_keeps_the_app_up(tmp_path, monkeypatch, caplog) -> None:
    import aiosqlite

    from app.infrastructure.persistence.sqlite import SqliteStore

    store = SqliteStore(tmp_path / "droidnote.db")
    await store.initialize()
    async with aiosqlite.connect(tmp_path / "droidnote.db") as db:
        await db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", ("asr_api_key", "sk-legacy"))
        await db.commit()

    def locked(*_args) -> None:
        raise OSError("keychain trancado")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(secrets, "_keychain_set", locked)
    assert await store.get_setting("asr_api_key") == "sk-legacy"
    assert "keychain trancado" in caplog.text
    assert "sk-legacy" not in caplog.text
