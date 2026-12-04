"""Pasta descartável com dados inventados para os critérios de navegador (tarefa B6 da spec)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.application.brief import BriefService
from app.application.tasks import TaskService
from app.core.config import Settings
from app.infrastructure.persistence.sqlite import SqliteStore
from scripts.seed_demo import MIC_OWNER, main, seed

MINE = {"Ana Souza", "Ana", "Você"}


async def _open(data_dir) -> SqliteStore:
    return SqliteStore(Settings(data_dir=data_dir).db_path)


def _owners(tasks) -> set[str]:
    """Donos distintos, com o microfone contado uma vez (Ana Souza, Ana e Você são a mesma pessoa)."""
    return {MIC_OWNER if task.owner in MINE else task.owner for task in tasks if task.owner}


async def test_seed_default_covers_the_browser_criteria(tmp_path) -> None:
    data_dir = tmp_path / "demo"
    ids = await seed(data_dir)
    store = await _open(data_dir)
    tasks = await store.list_tasks()
    open_tasks = [task for task in tasks if not task.done]

    # Microfone registrado como Ana Souza.
    me = await store.get_person(await store.get_setting("self_person_id") or "")
    assert me is not None and me.name == MIC_OWNER

    # 12 donos nas abertas; o microfone aparece pelo nome, pelo primeiro nome e como "Você".
    assert len(_owners(open_tasks)) == 12
    assert MINE <= {task.owner for task in open_tasks}

    # Uma feita à mão pelo dono do microfone.
    assert [task for task in tasks if task.done and not task.done_auto and task.owner == MIC_OWNER]

    # Duas marcadas pela reunião, de outras pessoas e dentro dos últimos 7 dias: uma com frase, uma sem.
    auto = [task for task in tasks if task.done_auto]
    assert len(auto) == 2 and all(task.done and task.owner not in MINE for task in auto)
    assert all(task.done_at and datetime.now(tz=UTC) - task.done_at < timedelta(days=7) for task in auto)
    [quoted] = [task for task in auto if task.done_quote]
    [bare] = [task for task in auto if not task.done_quote]
    assert quoted.done_session_id == ids["latest"]
    assert quoted.done_quote in " ".join(seg.text for seg in await store.list_segments(ids["latest"]))
    assert (bare.done_session_id, bare.done_quote) == (None, None)

    # Conversa com reunião anterior com ata, e conversa sem nenhuma.
    brief = BriefService(store)
    related = (await brief.for_session(ids["latest"])).related
    assert related and related[0].session.id == ids["previous"]
    assert related[0].overview and related[0].decisions
    assert (await brief.for_session(ids["alone"])).related == []
    assert await store.get_summary(ids["latest"]) is not None

    # O backend pode subir nesta pasta: a importação das atas antigas não roda e nada some.
    assert await TaskService(store).backfill() == 0
    assert len(await store.list_tasks()) == len(tasks)


async def test_seed_with_three_owners(tmp_path) -> None:
    await seed(tmp_path / "demo", owners=3)
    store = await _open(tmp_path / "demo")
    assert len(_owners(task for task in await store.list_tasks() if not task.done)) == 3


async def test_seed_self_variants(tmp_path) -> None:
    await seed(tmp_path / "none", self_mode="none")
    store = await _open(tmp_path / "none")
    assert not await store.get_setting("self_person_id")

    await seed(tmp_path / "dangling", self_mode="dangling")
    store = await _open(tmp_path / "dangling")
    dangling = await store.get_setting("self_person_id")
    assert dangling and await store.get_person(dangling) is None

    await seed(tmp_path / "no-open", self_mode="no-open-task")
    store = await _open(tmp_path / "no-open")
    me = await store.get_person(await store.get_setting("self_person_id") or "")
    assert me is not None and me.name == MIC_OWNER
    tasks = await store.list_tasks()
    assert [task for task in tasks if not task.done]  # as dos outros seguem abertas
    assert all(task.done for task in tasks if task.owner in MINE)


@pytest.mark.parametrize("name", ["DroidNote", "DroidNote-dev", "droidnote-DEV"])
async def test_seed_refuses_the_real_data_folders(tmp_path, name: str) -> None:
    with pytest.raises(SystemExit):
        await seed(tmp_path / name)
    assert not (tmp_path / name).exists()


async def test_seed_refuses_a_folder_that_is_not_empty(tmp_path) -> None:
    (tmp_path / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        await seed(tmp_path)
    assert [item.name for item in tmp_path.iterdir()] == ["keep.txt"]


def test_cli_requires_data_dir_and_seeds(tmp_path) -> None:
    with pytest.raises(SystemExit):
        main([])
    main(["--data-dir", str(tmp_path / "cli"), "--owners", "3", "--self", "none"])
    assert Settings(data_dir=tmp_path / "cli").db_path.exists()
