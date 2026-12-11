from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest
from httpx import AsyncClient

from app.application.bus import EventBus
from app.application.summarize import render_transcript, voice_label
from app.application.voices import LiveVoices, VoiceService, _keep_voices, _split_named, summarize_voices
from app.infrastructure.voice.tracker import SpeakerTracker
from app.domain.models import Session, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id
from tests.conftest import auth
from tests.fakes import FakeVoiceEmbedder


def _audio(level: float, seconds: float = 2.0) -> np.ndarray:
    # A média do sinal escolhe o protótipo do embedder falso.
    return np.full(int(16_000 * seconds), level, dtype=np.float32)


async def _session(store: SqliteStore, mode: str = "meeting") -> str:
    session = Session(
        id=new_id(),
        title="Teste",
        started_at=datetime.now(tz=UTC),
        ended_at=None,
        status="recording",
        capture_mode=mode,  # type: ignore[arg-type]
    )
    await store.create_session(session)
    return session.id


async def _record(service: VoiceService, store: SqliteStore, session_id: str, plan: list[tuple[float, str]]) -> None:
    clock = 0
    for level, text in plan:
        turns = service.label_window(session_id, "loopback", _audio(level), clock, [(0.0, 1.9, text)])
        assert turns is not None
        for turn in turns:
            segment = TranscriptSegment(
                id=new_id(),
                session_id=session_id,
                start_ms=turn.start_ms,
                end_ms=turn.end_ms,
                text=turn.text,
                source="loopback",
                speaker_cluster=turn.cluster,
                speaker_confidence=turn.confidence,
                speaker_id=turn.person_id,
            )
            await store.add_segment(segment)
            await service.persist_turn(segment, turn)
        clock += 2_500


@pytest.fixture
async def voices(tmp_path) -> tuple[VoiceService, SqliteStore]:
    store = SqliteStore(tmp_path / "voices.db")
    await store.initialize()
    return VoiceService(FakeVoiceEmbedder(), store, EventBus()), store


@pytest.mark.asyncio
async def test_live_labels_split_voices_and_refine_keeps_them(voices) -> None:
    service, store = voices
    session_id = await _session(store)
    assert await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, session_id, [(0.0, "oi"), (0.1, "tudo bem"), (0.0, "sim"), (0.1, "ótimo")])
    segments = await store.list_segments(session_id)
    clusters = [item.speaker_cluster for item in segments]
    # Janelas de 2 s: a segunda voz só nasce quando acumula fala suficiente.
    assert clusters[0] == clusters[2] == "v1"
    assert clusters[1] is None and clusters[3] == "v2"

    refined = await service.refine(session_id, final=True)
    assert [item.speaker_cluster for item in refined] == ["v1", "v2", "v1", "v2"]
    summary = summarize_voices(refined)
    assert [voice.cluster for voice in summary] == ["v1", "v2"]
    assert summary[0].segments == 2


@pytest.mark.asyncio
async def test_refine_holds_voice_count_until_it_repeats() -> None:
    rng = np.random.default_rng(31)
    centers = [c / np.linalg.norm(c) for c in rng.normal(size=(3, 64))]
    units = np.stack(
        [(c + rng.normal(scale=0.9 / 8, size=64)) for c in centers for _ in range(30)]
    ).astype(np.float32)
    units /= np.linalg.norm(units, axis=1, keepdims=True)
    three = [index // 30 for index in range(90)]
    live = LiveVoices(session_id="s", mode="meeting", self_person_id=None, call=True, tracker=SpeakerTracker())

    # Rodadas iniciais: nada é segurado, as vozes ainda estão chegando.
    two = [0 if index < 60 else 1 for index in range(90)]
    assert len(set(await VoiceService._settle_count(live, units, two, False))) == 2
    assert len(set(await VoiceService._settle_count(live, units, three, False))) == 3
    live.refines = 4

    first = await VoiceService._settle_count(live, units, three, False)
    assert len(set(first)) == 3 and live.accepted_count == 3
    # Uma rodada propõe 2 vozes: fica em espera, a sessão segue com 3.
    held = await VoiceService._settle_count(live, units, two, False)
    assert len(set(held)) == 3 and live.accepted_count == 3 and live.candidate_count == 2
    # Voltou a 3: o candidato cai.
    again = await VoiceService._settle_count(live, units, three, False)
    assert len(set(again)) == 3 and live.candidate_count is None
    # 2 vozes em duas rodadas seguidas: aceito.
    await VoiceService._settle_count(live, units, two, False)
    settled = await VoiceService._settle_count(live, units, two, False)
    assert len(set(settled)) == 2 and live.accepted_count == 2


def test_split_named_never_merges_two_named_voices() -> None:
    rng = np.random.default_rng(41)
    ana_voice, bruno_voice = (c / np.linalg.norm(c) for c in rng.normal(size=(2, 64)))
    units = np.stack(
        [ana_voice + rng.normal(scale=0.05, size=64) for _ in range(6)]
        + [bruno_voice + rng.normal(scale=0.05, size=64) for _ in range(6)]
    ).astype(np.float32)
    units /= np.linalg.norm(units, axis=1, keepdims=True)
    owners = [f"a{i}" for i in range(6)] + [f"b{i}" for i in range(6)]
    by_id = {}
    for index, owner in enumerate(owners):
        by_id[owner] = TranscriptSegment(
            id=owner,
            session_id="s",
            start_ms=index * 3_000,
            end_ms=index * 3_000 + 3_000,
            text="x",
            source="loopback",
            speaker_cluster="v1" if owner.startswith("a") else "v2",
        )
    links = {"v1": "ana", "v2": "bruno"}
    merged = [0] * 12
    split = _split_named(units, owners, merged, by_id, links)
    assert len(set(split)) == 2
    assert len(set(split[:6])) == 1 and len(set(split[6:])) == 1 and split[0] != split[6]
    # Sem pessoas diferentes no grupo, nada muda.
    assert _split_named(units, owners, merged, by_id, {"v1": "ana", "v2": "ana"}) == merged
    # Duas "pessoas" com a mesma impressão vocal são um erro de rótulo, não duas vozes.
    same = np.stack([ana_voice + rng.normal(scale=0.05, size=64) for _ in range(12)]).astype(np.float32)
    same /= np.linalg.norm(same, axis=1, keepdims=True)
    assert _split_named(same, owners, merged, by_id, links) == merged


@pytest.mark.asyncio
async def test_refine_keeps_a_name_when_its_voice_is_absorbed(voices) -> None:
    service, store = voices
    session_id = await _session(store)
    await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, session_id, [(0.0, "a"), (0.0, "b"), (0.0, "c")])
    # O usuário dá nome a uma voz que o motor, por engano, tinha separado da v1.
    mateus = await store.create_person("Mateus")
    segments = await store.list_segments(session_id)
    from dataclasses import replace

    await store.save_segment(replace(segments[2], speaker_cluster="v9"))
    await store.assign_cluster_person(session_id, "v9", mateus.id)
    # O reagrupamento junta tudo numa voz só (é a mesma voz), mas nada se funde
    # numa voz com nome: a v9 fica com o nome e a v1 sem nome fica com a chave.
    refined = await service.refine(session_id, final=True)
    assert [item.speaker_cluster for item in refined] == ["v1", "v1", "v9"]
    assert [item.speaker_id for item in refined] == [None, None, mateus.id]


@pytest.mark.asyncio
async def test_refine_keeps_one_voice_per_person_and_forgets_automatic_links(voices) -> None:
    service, store = voices
    session_id = await _session(store)
    await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, session_id, [(0.0, "a"), (0.1, "b"), (0.0, "c"), (0.1, "d"), (0.1, "e")])
    await service.refine(session_id, final=False)
    ana = await store.create_person("Ana")
    # Duas vozes vinculadas à mesma pessoa (sessão antiga ou engano): fica uma.
    await store.assign_cluster_person(session_id, "v1", ana.id)
    await store.assign_cluster_person(session_id, "v2", ana.id)
    refined = await service.refine(session_id, final=True)
    people = {item.speaker_cluster: item.speaker_id for item in refined}
    assert list(people.values()).count(ana.id) == 1
    links = await store.list_session_voices(session_id)
    assert list(links.values()).count(ana.id) == 1
    # Reconhecimento automático por impressão vocal não vira vínculo gravado.
    other = await _session(store)
    await service.begin(other, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, other, [(0.1, "x"), (0.0, "y"), (0.1, "z")])
    await service.refine(other, final=True)
    assert await store.list_session_voices(other) == {}


@pytest.mark.asyncio
async def test_naming_a_voice_names_every_turn_and_is_remembered(voices) -> None:
    service, store = voices
    first = await _session(store)
    await service.begin(first, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, first, [(0.0, "a"), (0.1, "b"), (0.0, "c")])
    await service.refine(first, final=True)
    ana = await store.create_person("Ana")
    await service.assign(first, "v1", ana.id)
    named = await store.list_segments(first)
    assert [item.speaker_id for item in named] == [ana.id, None, ana.id]
    assert ana.id in await store.voiceprint_people()

    # Gravação seguinte: a voz da Ana é reconhecida sem rotular nada.
    second = await _session(store)
    await service.begin(second, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, second, [(0.1, "x"), (0.0, "y")])
    later = await store.list_segments(second)
    assert later[1].speaker_id == ana.id
    assert later[0].speaker_id is None


@pytest.mark.asyncio
async def test_locked_turn_keeps_manual_name_after_refine(voices) -> None:
    service, store = voices
    session_id = await _session(store)
    await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, session_id, [(0.0, "a"), (0.0, "b")])
    bruno = await store.create_person("Bruno")
    segment = (await store.list_segments(session_id))[1]
    from dataclasses import replace

    await store.save_segment(replace(segment, speaker_id=bruno.id, speaker_locked=True))
    refined = await service.refine(session_id, final=True)
    assert refined[1].speaker_id == bruno.id
    assert refined[1].speaker_locked is True


@pytest.mark.asyncio
async def test_dictation_links_mic_voice_to_self(voices) -> None:
    service, store = voices
    me = await store.create_person("Eu")
    session_id = await _session(store, mode="dictation")
    await service.begin(session_id, mode="dictation", self_person_id=me.id, call=False)
    turns = service.label_window(session_id, "mic", _audio(0.0), 0, [(0.0, 1.9, "lembrete")])
    assert turns and turns[0].person_id == me.id


@pytest.mark.asyncio
async def test_engine_off_returns_none_so_capture_falls_back(voices) -> None:
    service, store = voices
    service.embedder.ready = False  # type: ignore[union-attr]
    session_id = await _session(store)
    assert await service.begin(session_id, mode="meeting", self_person_id=None, call=True) is False
    assert service.label_window(session_id, "mic", _audio(0.0), 0, [(0.0, 1.0, "oi")]) is None


@pytest.mark.asyncio
async def test_probe_matches_known_voice_without_creating_new_ones(voices) -> None:
    service, store = voices
    session_id = await _session(store)
    await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, session_id, [(0.0, "a")])
    found = service.probe(session_id, _audio(0.0, 1.5))
    assert found is not None and found[0] == "v1"
    assert service.probe(session_id, _audio(0.2, 1.5)) is None


@pytest.mark.asyncio
async def test_probe_names_a_known_person_before_any_transcript(voices) -> None:
    service, store = voices
    first = await _session(store)
    await service.begin(first, mode="meeting", self_person_id=None, call=True)
    await _record(service, store, first, [(0.0, "a"), (0.1, "b")])
    await service.refine(first, final=True)
    ana = await store.create_person("Ana")
    await service.assign(first, "v1", ana.id)

    second = await _session(store)
    await service.begin(second, mode="meeting", self_person_id=None, call=True)
    # Nenhuma fala transcrita ainda: a primeira sonda só anota, a segunda confirma o nome.
    assert service.probe(second, _audio(0.0, 1.5)) is None
    found = service.probe(second, _audio(0.0, 1.5))
    assert found is not None and found[0] is None and found[1] == ana.id
    # Voz desconhecida zera a confirmação; a Ana precisa de duas sondas de novo.
    assert service.probe(second, _audio(0.1, 1.5)) is None
    assert service.probe(second, _audio(0.0, 1.5)) is None
    assert service.probe(second, _audio(0.0, 1.5)) == (None, ana.id, 1.0)
    # Depois de uma fala dela, a sonda devolve a voz da sessão já com o nome.
    await _record(service, store, second, [(0.0, "oi")])
    assert service.probe(second, _audio(0.0, 1.5)) == ("v1", ana.id, 1.0)


def test_unnamed_voices_reach_the_note_prompt() -> None:
    segments = [
        TranscriptSegment(id="1", session_id="s", start_ms=0, end_ms=1000, text="Proponho sexta.", speaker_cluster="v2"),
        TranscriptSegment(id="2", session_id="s", start_ms=1000, end_ms=2000, text="Fechado.", speaker_id="p1"),
    ]
    rendered = render_transcript(segments, {"p1": "Tomás"}, "pt")
    assert "Voz 2: Proponho sexta." in rendered
    assert "Tomás: Fechado." in rendered
    assert voice_label("v3", "en") == "Speaker 3"


# ------------------------------------------- vozes que somem e voltam (2.6.3)

_DIM = 64
_CENTERS = [c / np.linalg.norm(c) for c in np.random.default_rng(5).normal(size=(6, _DIM))]


class _Turns:
    """Grava turnos sintéticos com impressões de 64 dimensões, como o ao vivo faria."""

    def __init__(self, store: SqliteStore, session_id: str) -> None:
        self.store, self.session_id, self.clock = store, session_id, 0
        self.rng = np.random.default_rng(7)

    async def add(self, voice: int, key: str | None, frames: int = 8) -> None:
        segment = TranscriptSegment(
            id=new_id(), session_id=self.session_id, start_ms=self.clock, end_ms=self.clock + 3_000,
            text="x", source="loopback", speaker_cluster=key, speaker_confidence=0.8,
        )
        self.clock += 3_000
        stack = np.stack(
            [_CENTERS[voice] + self.rng.normal(scale=0.12, size=_DIM) for _ in range(frames)]
        ).astype(np.float32)
        stack /= np.linalg.norm(stack, axis=1, keepdims=True)
        await self.store.add_segment(segment)
        await self.store.save_segment_voice(
            segment.id, self.session_id, dim=_DIM, embedding=stack.sum(0).astype(np.float32).tobytes(),
            frames=stack.astype(np.float16).tobytes(), frame_count=frames,
        )


def _panel(segments) -> dict[str, int]:
    return {voice.cluster: voice.segments for voice in summarize_voices(segments)}


async def _live_session(service: VoiceService, store: SqliteStore, monkeypatch) -> tuple[str, _Turns]:
    import app.application.voices as voices_module

    monkeypatch.setattr(voices_module, "MAX_REFINE_FRAMES", 120)
    session_id = await _session(store)
    await service.begin(session_id, mode="meeting", self_person_id=None, call=True)
    return session_id, _Turns(store, session_id)


def _gated_spectral(monkeypatch):
    """A primeira reanálise para dentro do agrupamento até o teste liberar."""
    import threading

    import app.application.voices as voices_module

    real = voices_module.spectral_labels
    entered, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def gated(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(voices_module, "spectral_labels", gated)
    return entered, release


@pytest.mark.asyncio
async def test_refine_keeps_a_new_voice_with_enough_speech(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(4):
        await turns.add(2, "v3")  # 12 s, acima do piso
    for _ in range(40):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    assert set(_panel(await service.refine(session_id, final=True))) == {"v1", "v2", "v3"}


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
async def test_refine_keeps_a_just_born_short_voice_while_live(voices, monkeypatch, final) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(40):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    await turns.add(2, "v3", frames=2)
    panel = set(_panel(await service.refine(session_id, final=final)))
    assert panel == ({"v1", "v2"} if final else {"v1", "v2", "v3"})


async def _tiny_voice_then_talk(turns: _Turns) -> None:
    """Uma voz sem nome de um turno só, e depois mais de um minuto de conversa."""
    await turns.add(0, "v1")
    await turns.add(2, "v3", frames=2)
    for _ in range(20):
        await turns.add(0, "v1")
        await turns.add(1, "v2")


@pytest.mark.asyncio
async def test_refine_folds_a_tiny_unnamed_voice(voices, monkeypatch, caplog) -> None:
    import logging

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    with caplog.at_level(logging.INFO, logger="droidnote.voices"):
        refined = await service.refine(session_id)
    assert "v3" not in _panel(refined)
    assert refined[1].speaker_cluster in {"v1", "v2"}
    assert sum("voices folded short key=v3" in r.getMessage() for r in caplog.records) == 1
    assert "v3" not in _panel(await service.refine(session_id, final=True))


@pytest.mark.asyncio
async def test_auto_recognized_voice_absorbs_its_fragment(voices, monkeypatch) -> None:
    from dataclasses import replace

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(20):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    for _ in range(4):
        await turns.add(0, "v3")  # 12 s da mesma voz da v1, chave à parte
    ana = await store.create_person("Ana")
    for item in await store.list_segments(session_id):
        if item.speaker_cluster == "v1":
            await store.save_segment(replace(item, speaker_id=ana.id))
    refined = await service.refine(session_id, final=True)
    assert set(_panel(refined)) == {"v1", "v2"}
    assert await store.list_session_voices(session_id) == {"v3": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("how", ["link", "locked"])
async def test_user_named_short_voice_is_never_folded(voices, monkeypatch, how, final) -> None:
    from dataclasses import replace

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    ana = await store.create_person("Ana")
    if how == "link":
        await service.assign(session_id, "v3", ana.id)
    else:
        tiny = (await store.list_segments(session_id))[1]
        await store.save_segment(replace(tiny, speaker_id=ana.id, speaker_locked=True))
    refined = await service.refine(session_id, final=final)
    assert (refined[1].speaker_cluster, refined[1].speaker_id) == ("v3", ana.id)


async def _auto_name(store: SqliteStore, session_id: str, names: dict[str, str], tiny: str | None = None) -> None:
    """Nome reconhecido pela impressão ao vivo: speaker_id sem trava."""
    from dataclasses import replace

    for index, item in enumerate(await store.list_segments(session_id)):
        person = tiny if index == 1 and tiny else names.get(item.speaker_cluster or "")
        if person:
            await store.save_segment(replace(item, speaker_id=person))


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
@pytest.mark.parametrize("others_named", [True, False])
async def test_auto_matched_short_voice_is_not_folded_into_another_person(
    voices, monkeypatch, final, others_named
) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    jose, ana, bruno = [await store.create_person(n) for n in ("José", "Ana", "Bruno")]
    others = {"v1": ana.id, "v2": bruno.id} if others_named else {}
    await _auto_name(store, session_id, others, tiny=jose.id)
    refined = await service.refine(session_id, final=final)
    assert refined[1].speaker_cluster == "v3"  # a pessoa é refeita pela impressão; a chave não some


@pytest.mark.parametrize("holder", ["", "v1"])
def test_auto_matched_short_voice_is_not_folded_into_a_group_with_no_person(holder) -> None:
    """3 s de v3 reconhecida como José, absorvida por um grupo sem chave ou com
    chave sem nome: a chave v3 volta, não some no grupo sem pessoa."""
    by_id = {
        "a": TranscriptSegment(id="a", session_id="s", start_ms=0, end_ms=30_000, text="", speaker_cluster=holder or None),
        "b": TranscriptSegment(id="b", session_id="s", start_ms=30_000, end_ms=33_000, text="", speaker_cluster="v3"),
    }
    group_of = {"a": 0, "b": 0}
    key_of = {0: holder} if holder else {}
    units = np.eye(2, dtype=np.float32)  # vozes diferentes: sem fusão por parecença
    _keep_voices(units, ["a", "b"], group_of, key_of, by_id, {"v3": "jose"}, {}, final=True, now_ms=33_000)
    assert group_of["b"] != 0 and key_of[group_of["b"]] == "v3"


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
async def test_auto_matched_short_fragment_folds_into_same_person(voices, monkeypatch, final) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await turns.add(0, "v1")
    await turns.add(0, "v3", frames=2)  # 3 s da voz da v1, chave à parte
    for _ in range(20):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    ana, bruno = await store.create_person("Ana"), await store.create_person("Bruno")
    await _auto_name(store, session_id, {"v1": ana.id, "v2": bruno.id}, tiny=ana.id)
    refined = await service.refine(session_id, final=final)
    assert set(_panel(refined)) == {"v1", "v2"}
    assert refined[1].speaker_cluster == "v1"


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
async def test_tiny_fragment_folds_into_a_user_named_voice(voices, monkeypatch, final) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    ana, bruno = await store.create_person("Ana"), await store.create_person("Bruno")
    await service.assign(session_id, "v1", ana.id)
    await service.assign(session_id, "v2", bruno.id)
    refined = await service.refine(session_id, final=final)
    assert set(_panel(refined)) == {"v1", "v2"}
    people = {"v1": ana.id, "v2": bruno.id}
    assert refined[1].speaker_id == people[refined[1].speaker_cluster]


@pytest.mark.asyncio
async def test_folded_number_is_not_reused_after_restart(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    await service.refine(session_id)
    service._live.pop(session_id)  # backend reiniciado: sem o contador do ao vivo
    for _ in range(5):
        await turns.add(3, None)
    assert set(_panel(await service.refine(session_id, final=True))) == {"v1", "v2", "v4"}


@pytest.mark.asyncio
async def test_folded_number_is_never_reused(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    await service.refine(session_id)
    for _ in range(5):
        await turns.add(3, None)  # voz nova, ainda sem chave
    refined = await service.refine(session_id)
    assert set(_panel(refined)) == {"v1", "v2", "v4"}


@pytest.mark.asyncio
async def test_tracker_rebuild_drops_folded_voice(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    await _tiny_voice_then_talk(turns)
    await service.refine(session_id)
    assert "v3" not in service._live[session_id].tracker.clusters


@pytest.mark.asyncio
async def test_refine_keeps_keys_when_a_round_merges(voices, monkeypatch) -> None:
    import app.application.voices as voices_module

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        for voice in range(3):
            await turns.add(voice, f"v{voice + 1}")
    before = {item.id: item.speaker_cluster for item in await store.list_segments(session_id)}
    real = voices_module.spectral_labels
    # Uma rodada funde por engano duas vozes distintas.
    monkeypatch.setattr(
        voices_module, "spectral_labels",
        lambda units, *a, **k: [0 if label == 1 else label for label in real(units, *a, **k)],
    )
    refined = await service.refine(session_id)
    assert {item.id: item.speaker_cluster for item in refined} == before


@pytest.mark.asyncio
async def test_refine_keeps_keys_when_a_round_splits(voices, monkeypatch) -> None:
    import app.application.voices as voices_module

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        for voice in range(3):
            await turns.add(voice, f"v{voice + 1}")
    before = {item.id: item.speaker_cluster for item in await store.list_segments(session_id)}
    real = voices_module.spectral_labels
    calls = {"n": 0}

    # A primeira rodada (sem histerese) parte uma voz em duas por engano; a segunda acerta.
    def split_once(units, *a, **k):
        calls["n"] += 1
        labels = list(real(units, *a, **k))
        if calls["n"] == 1:
            same = [i for i, label in enumerate(labels) if label == labels[0]]
            for i in same[len(same) // 2:]:
                labels[i] = 99
        return labels

    monkeypatch.setattr(voices_module, "spectral_labels", split_once)
    for _ in range(2):
        refined = await service.refine(session_id)
        assert {item.id: item.speaker_cluster for item in refined} == before
        assert set(_panel(refined)) == {"v1", "v2", "v3"}


@pytest.mark.asyncio
async def test_stop_during_live_refine_keeps_names_and_voices(voices, monkeypatch) -> None:
    import asyncio

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        for voice in range(3):
            await turns.add(voice, f"v{voice + 1}")
    entered, release = _gated_spectral(monkeypatch)
    live_refine = asyncio.create_task(service.refine(session_id))
    await asyncio.to_thread(entered.wait, 10)
    ana = await store.create_person("Ana")
    naming = asyncio.create_task(service.assign(session_id, "v2", ana.id))
    for _ in range(4):
        await turns.add(3, "v4")
    stopping = asyncio.create_task(service.finish(session_id))
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.gather(live_refine, naming, stopping)

    assert await store.list_session_voices(session_id) == {"v2": ana.id}
    final = await store.list_segments(session_id)
    assert set(_panel(final)) == {"v1", "v2", "v3", "v4"}
    assert all(item.speaker_id == ana.id for item in final if item.speaker_cluster == "v2")


async def _keys(store: SqliteStore, session_id: str) -> list[str | None]:
    return [item.speaker_cluster for item in await store.list_segments(session_id)]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["user", "voiceprint"])
async def test_named_voice_never_merges_into_another(voices, monkeypatch, how) -> None:
    from dataclasses import replace

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    # v1 (sem nome) e v2 (com nome) soam iguais; v3 é outra voz. v1 fala mais.
    for _ in range(12):
        await turns.add(0, "v1")
        await turns.add(1, "v3")
    for _ in range(5):
        await turns.add(0, "v2")
    ana = await store.create_person("Ana")
    if how == "user":
        await store.assign_cluster_person(session_id, "v2", ana.id)
    else:
        for item in await store.list_segments(session_id):
            if item.speaker_cluster == "v2":
                await store.save_segment(replace(item, speaker_id=ana.id))
    before = await _keys(store, session_id)

    # Nada se funde numa voz com nome, nem a sem nome que soa igual (decisão do
    # CEO: até voz de mulher já entrou na de um homem com nome). Sem impressão
    # salva, o vínculo "por impressão" daqui cai na 1ª rodada; por isso só uma.
    for final in (False, True) if how == "user" else (True,):
        refined = await service.refine(session_id, final=final)
        assert [item.speaker_cluster for item in refined] == before
    for old, item in zip(before, refined):
        if old == "v2" and how == "user":
            assert item.speaker_id == ana.id
        if old == "v1":
            assert item.speaker_id is None


@pytest.mark.asyncio
async def test_two_keys_of_the_same_person_still_merge(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    # Duas chaves da mesma pessoa (no ditado, toda voz do microfone é de quem grava).
    for _ in range(12):
        await turns.add(0, "v1")
        await turns.add(1, "v3")
    for _ in range(5):
        await turns.add(0, "v2")
    me = await store.create_person("Eu")
    await store.assign_cluster_person(session_id, "v1", me.id)
    await store.assign_cluster_person(session_id, "v2", me.id)
    before = await _keys(store, session_id)

    refined = await service.refine(session_id, final=True)
    assert [item.speaker_cluster for item in refined] == ["v3" if old == "v3" else "v1" for old in before]


@pytest.mark.asyncio
async def test_two_named_voices_with_the_same_print_never_merge(voices, monkeypatch) -> None:
    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(8):
        await turns.add(0, "v1")
        await turns.add(0, "v2")
        await turns.add(1, "v3")
    ana, bruno = await store.create_person("Ana"), await store.create_person("Bruno")
    await store.assign_cluster_person(session_id, "v1", ana.id)
    await store.assign_cluster_person(session_id, "v2", bruno.id)
    before = await _keys(store, session_id)
    for final in (False, True):
        assert await _keys(store, session_id) == before
        await service.refine(session_id, final=final)
    assert await _keys(store, session_id) == before
    assert await store.list_session_voices(session_id) == {"v1": ana.id, "v2": bruno.id}


@pytest.mark.asyncio
async def test_named_turns_taken_by_another_voice_go_back(voices, monkeypatch) -> None:
    import app.application.voices as voices_module

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    # Um turno que o ao vivo pôs na v1 por engano, mas que soa como a v2.
    await turns.add(1, "v1")
    ana = await store.create_person("Ana")
    await store.assign_cluster_person(session_id, "v1", ana.id)
    before = await _keys(store, session_id)
    real = voices_module.spectral_labels

    # A rodada põe um terço dos turnos da Ana no grupo da v2 (onde o turno errado já está).
    def steal(units, *a, **k):
        labels = list(real(units, *a, **k))
        ana_label, other = labels[0], next(label for label in labels if label != labels[0])
        mine = [i for i, label in enumerate(labels) if label == ana_label]
        for i in mine[-len(mine) // 3:]:
            labels[i] = other
        return labels

    monkeypatch.setattr(voices_module, "spectral_labels", steal)
    after = [item.speaker_cluster for item in await service.refine(session_id)]
    # Turno que soa como a Ana volta para ela; o que soa como a v2 fica na v2.
    assert after[:-1] == before[:-1]
    assert after[-1] == "v2"


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [False, True])
async def test_named_voice_whose_group_goes_to_another_name_stays(voices, monkeypatch, final) -> None:
    from dataclasses import replace

    import app.application.voices as voices_module

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(12):
        await turns.add(0, "v1")  # homem, Bruno (nome do usuário)
        await turns.add(2, "v3")  # outra voz, sem nome
    for _ in range(6):
        await turns.add(1, "v2")  # mulher, Ana (reconhecida pela impressão)
    for voice, key in ((3, "v3"), (3, "v3"), (3, "v2")):
        await turns.add(voice, key)
    bruno, ana = await store.create_person("Bruno"), await store.create_person("Ana")
    await store.assign_cluster_person(session_id, "v1", bruno.id)
    for item in await store.list_segments(session_id):
        if item.speaker_cluster == "v2":
            await store.save_segment(replace(item, speaker_id=ana.id))
    before = await _keys(store, session_id)

    # A rodada junta o homem e a mulher num grupo e cria um grupo pequeno a mais.
    def merge(units, *a, **k):
        return [{0: 0, 1: 0, 2: 1, 3: 2}[int(np.argmax([float(u @ c) for c in _CENTERS[:4]]))] for u in units]

    async def as_is(live, units, labels, final):
        return labels

    monkeypatch.setattr(voices_module, "spectral_labels", merge)
    monkeypatch.setattr(service, "_settle_count", as_is)
    after = [item.speaker_cluster for item in await service.refine(session_id, final=final)]
    assert [a for b, a in zip(before, after) if b == "v2"][:6] == ["v2"] * 6


@pytest.mark.asyncio
async def test_named_turns_in_a_new_group_do_not_fold_into_another_voice(voices, monkeypatch) -> None:
    import app.application.voices as voices_module

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        await turns.add(0, "v1")
        await turns.add(1, "v2")
    ana = await store.create_person("Ana")
    await store.assign_cluster_person(session_id, "v2", ana.id)
    before = await _keys(store, session_id)
    real = voices_module.spectral_labels

    # A rodada põe três turnos da v1 e dois da Ana num grupo novo, de maioria v1.
    def split(units, *a, **k):
        labels = list(real(units, *a, **k))
        per = len(labels) // 20
        for turn in (0, 2, 4, 1, 3):
            labels[turn * per:(turn + 1) * per] = [99] * per
        return labels

    monkeypatch.setattr(voices_module, "spectral_labels", split)
    assert [item.speaker_cluster for item in await service.refine(session_id)] == before


@pytest.mark.asyncio
async def test_live_voice_born_during_refine_survives_rebuild(voices, monkeypatch) -> None:
    import asyncio

    service, store = voices
    session_id, turns = await _live_session(service, store, monkeypatch)
    for _ in range(10):
        for voice in range(3):
            await turns.add(voice, f"v{voice + 1}")
    entered, release = _gated_spectral(monkeypatch)
    live_refine = asyncio.create_task(service.refine(session_id))
    await asyncio.to_thread(entered.wait, 10)
    # O ao vivo cria a v4 enquanto a reanálise roda.
    live = service._live[session_id]
    with live.lock:
        live.tracker.restore("v4", _CENTERS[3].astype(np.float32), 3.0, None, "loopback")
    await turns.add(3, "v4")
    release.set()
    await live_refine
    tracker = service._live[session_id].tracker
    assert "v4" in tracker.clusters and tracker._next > 4
    assert {"v1", "v2", "v3"} <= set(tracker.clusters)


# ------------------------------------------------------------------- API


@pytest.mark.asyncio
async def test_voice_endpoints_name_a_voice(client: AsyncClient, app) -> None:
    container = app.state.container
    store = container.store
    container.voices = VoiceService(FakeVoiceEmbedder(), store, container.bus)
    session_id = await _session(store)
    for index, cluster in enumerate(["v1", "v2", "v1"]):
        await store.add_segment(
            TranscriptSegment(
                id=new_id(),
                session_id=session_id,
                start_ms=index * 1000,
                end_ms=index * 1000 + 900,
                text=f"fala {index}",
                speaker_cluster=cluster,
            )
        )

    listed = await client.get(f"/sessions/{session_id}/voices", headers=auth())
    assert listed.status_code == 200
    body = listed.json()
    assert body["engine_ready"] is True
    assert [voice["cluster"] for voice in body["voices"]] == ["v1", "v2"]

    named = await client.put(f"/sessions/{session_id}/voices/v1", headers=auth(), json={"name": "Carla"})
    assert named.status_code == 200
    voices = {voice["cluster"]: voice for voice in named.json()["voices"]}
    assert voices["v1"]["person_name"] == "Carla"
    assert [item["speaker_name"] for item in named.json()["segments"]] == ["Carla", None, "Carla"]

    missing = await client.put(f"/sessions/{session_id}/voices/v9", headers=auth(), json={"name": "X"})
    assert missing.status_code == 404

    people = await client.get("/people", headers=auth())
    assert any(person["name"] == "Carla" for person in people.json())


@pytest.mark.asyncio
async def test_patching_a_clustered_segment_names_the_whole_voice(client: AsyncClient, app) -> None:
    container = app.state.container
    store = container.store
    container.voices = VoiceService(FakeVoiceEmbedder(), store, container.bus)
    session_id = await _session(store)
    ids = []
    for index, cluster in enumerate(["v1", "v2", "v1"]):
        segment_id = new_id()
        ids.append(segment_id)
        await store.add_segment(
            TranscriptSegment(id=segment_id, session_id=session_id, start_ms=index * 1000, end_ms=index * 1000 + 900, text="x", speaker_cluster=cluster)
        )
    response = await client.patch(
        f"/sessions/{session_id}/segments/{ids[0]}", headers=auth(), json={"name": "Davi", "apply_forward": True}
    )
    assert response.status_code == 200
    segments = await store.list_segments(session_id)
    davi = segments[0].speaker_id
    assert davi and segments[2].speaker_id == davi and segments[1].speaker_id is None
    assert segments[0].speaker_locked is False

    only_this = await client.patch(
        f"/sessions/{session_id}/segments/{ids[1]}", headers=auth(), json={"speaker_id": davi, "apply_forward": False}
    )
    assert only_this.status_code == 200
    assert only_this.json()["speaker_locked"] is True
