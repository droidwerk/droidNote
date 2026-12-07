"""Pasta descartável com dados inventados para os critérios de navegador (tarefa B6 da spec)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.application.brief import BriefService
from app.application.tasks import TaskService
from app.core.config import Settings
from app.infrastructure.persistence.sqlite import SqliteStore
from scripts.seed_demo import MIC_OWNER, RECENT_MODES, SELF_MODES, main, seed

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

    # Uma aberta de outra pessoa que a reunião sugere como feita (S1c, C61): frase na fala de `latest`.
    [suggested] = [task for task in tasks if task.done_suggested]
    assert not suggested.done and not suggested.done_auto and suggested.owner not in MINE
    assert suggested.done_session_id == ids["latest"]
    assert suggested.done_quote and suggested.done_quote != quoted.done_quote
    assert suggested.done_quote in [seg.text for seg in await store.list_segments(ids["latest"])]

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


# --- Tarefa S1 da spec today-screen-sidebar-series: assistente desligado, --recent e a regra do dia 0.


@pytest.mark.parametrize(
    "options",
    [{"self_mode": mode} for mode in SELF_MODES] + [{"recent": mode} for mode in RECENT_MODES],
    ids=lambda options: "-".join(options.values()),
)
async def test_seed_turns_the_setup_wizard_off_in_every_mode(tmp_path, options: dict[str, str]) -> None:
    await seed(tmp_path / "demo", **options)
    store = await _open(tmp_path / "demo")
    assert await store.get_setting("disclaimer_accepted") == "1"
    assert await store.get_setting("setup_complete") == "1"


async def test_seed_recent_series_adds_17_sessions(tmp_path) -> None:
    ids = await seed(tmp_path / "demo", recent="series")
    store = await _open(tmp_path / "demo")
    sessions = await store.list_sessions()
    assert len(sessions) == 20
    assert set(ids) == {"previous", "latest", "alone"}
    assert set(ids.values()) <= {item.id for item in sessions}
    titles = [item.title for item in sessions]
    assert titles.count("Daily Squad Codex") == 5
    # A Daily do dia é a conversa mais nova da pasta.
    assert max(sessions, key=lambda item: item.started_at).title == "Daily Squad Codex"
    [lecture] = [item for item in sessions if item.capture_mode == "lecture"]
    assert lecture.title == "Aula 28/10/2026 19:00"


async def test_seed_day_zero_sessions_stay_inside_today_right_after_midnight(tmp_path) -> None:
    now = datetime.now().astimezone().replace(hour=0, minute=10, second=0, microsecond=0)
    await seed(tmp_path / "demo", recent="series", now=now)
    store = await _open(tmp_path / "demo")
    today = [item for item in await store.list_sessions() if item.started_at.astimezone(now.tzinfo).date() == now.date()]
    assert all(item.started_at < now and item.ended_at and item.ended_at <= now for item in today)
    call, daily = sorted(today, key=lambda item: item.started_at)
    assert (call.title, daily.title) == ("Call com fornecedor de áudio", "Daily Squad Codex")
    assert call.started_at < daily.started_at


async def test_seed_recent_empty_writes_only_the_settings(tmp_path) -> None:
    assert await seed(tmp_path / "demo", recent="empty", owners=99, self_mode="whatever") == {}
    store = await _open(tmp_path / "demo")
    assert await store.list_sessions() == []
    assert await store.list_tasks() == []
    assert await store.list_people() == []
    assert not await store.get_setting("self_person_id")


def test_cli_recent_empty(tmp_path) -> None:
    main(["--data-dir", str(tmp_path / "cli"), "--recent", "empty"])
    assert Settings(data_dir=tmp_path / "cli").db_path.exists()


async def test_seed_advisor_adds_comments_to_latest(tmp_path) -> None:
    # Critérios C34 (S2: um por espécie ligada por padrão) e C59 (S4: um recall cuja fonte é a conversa previous).
    data_dir = tmp_path / "demo"
    ids = await seed(data_dir, advisor=True)
    store = await _open(data_dir)
    comments = await store.list_advisor_comments(ids["latest"])
    assert sorted(c.kind for c in comments) == ["outside", "outside", "question", "recall", "task", "time"]
    assert all(c.text and "{" not in c.text for c in comments)
    # C70 (S5): uma resposta da web com a fonte e uma resposta simples, sem rótulo.
    web, plain_answer = sorted((c for c in comments if c.kind == "outside"), key=lambda c: c.source_kind or "")[::-1]
    assert web.source_kind == "web" and web.source_url == "https://learn.example.com/a"
    assert plain_answer.source_kind is None and plain_answer.source_url is None
    [recall] = [c for c in comments if c.kind == "recall"]
    assert recall.source_session_id == ids["previous"] and recall.source_kind == "task"
    assert recall.source_title and recall.quote in recall.text
    await store.set_session_deleted(ids["previous"], datetime.now(tz=UTC))
    assert len(await store.list_advisor_comments(ids["latest"])) == 5
    assert await store.list_advisor_comments(ids["alone"]) == []
    plain = tmp_path / "plain"
    plain_ids = await seed(plain)
    assert await (await _open(plain)).list_advisor_comments(plain_ids["latest"]) == []
