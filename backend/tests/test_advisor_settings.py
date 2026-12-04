from __future__ import annotations

import pytest
from httpx import AsyncClient

import app.application.setup as setup_service
from app.core.hardware import advisor_heavy
from tests.conftest import auth


async def _mode(client: AsyncClient) -> str:
    response = await client.get("/setup/settings", headers=auth())
    assert response.status_code == 200
    return response.json()["advisor_mode"]


async def test_c1_missing_or_unknown_mode_reads_off(client: AsyncClient, app) -> None:
    assert await _mode(client) == "off"
    store = app.state.container.store
    # Instalação atualizada: outras chaves gravadas, nenhuma do Conselheiro.
    await store.set_setting("auto_gain", "0")
    await store.set_setting("consent_message", "Aviso antigo.")
    assert await _mode(client) == "off"
    await store.set_setting("advisor_mode", "loud")
    assert await _mode(client) == "off"


async def test_c2_put_mode_roundtrip_and_rejects_unknown(client: AsyncClient, app) -> None:
    saved = await client.put("/setup/settings", headers=auth(), json={"advisor_mode": "ask"})
    assert saved.status_code == 200 and saved.json()["advisor_mode"] == "ask"
    assert await _mode(client) == "ask"

    bad = await client.put("/setup/settings", headers=auth(), json={"advisor_mode": "loud"})
    assert bad.status_code == 422
    assert await app.state.container.store.get_setting("advisor_mode") == "ask"

    other = await client.put("/setup/settings", headers=auth(), json={"auto_gain": False})
    assert other.status_code == 200
    assert await _mode(client) == "ask"


@pytest.mark.parametrize(
    ("ram", "vram", "cuda", "heavy"),
    [
        (16, 8, True, False),
        (16, 0, False, True),
        (8, 8, True, True),
        (32, 4, True, True),
        (0, 8, True, False),
        (16, 6, True, False),
    ],
)
def test_c3_advisor_heavy_thresholds(ram: float, vram: float, cuda: bool, heavy: bool) -> None:
    assert advisor_heavy(ram, vram, cuda) is heavy


async def test_c4_heavy_flag_follows_engine_and_probes_once(
    client: AsyncClient, app, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"ram": 0, "vram": 0, "cuda": 0}

    def probe(name: str, value):
        def fake() -> object:
            calls[name] += 1
            return value

        return fake

    monkeypatch.setattr(setup_service, "total_ram_gb", probe("ram", 8.0))
    monkeypatch.setattr(setup_service, "vram_gb", probe("vram", 0.0))
    monkeypatch.setattr(setup_service, "cuda_usable", probe("cuda", False))
    settings = app.state.container.settings

    settings.provider = "neste_pc"
    first = await client.get("/setup/settings", headers=auth())
    second = await client.get("/setup/settings", headers=auth())
    assert first.json()["advisor_heavy"] is True and second.json()["advisor_heavy"] is True
    assert calls == {"ram": 1, "vram": 1, "cuda": 1}

    settings.provider = "openai"
    cloud = await client.get("/setup/settings", headers=auth())
    assert cloud.json()["advisor_heavy"] is False
