from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.infrastructure.asr.whisper_engine import (
    WhisperEngine,
    _drop_loop_words,
    _is_cuda_runtime_error,
    _segment_is_speech,
    _select_device,
    _whisper_importable,
    build_asr_prompt,
    filter_transcript,
    whisper_language_arg,
)


def test_whisper_library_is_importable() -> None:
    assert _whisper_importable() is True


def test_select_device_uses_cpu_when_cublas_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.infrastructure.asr.whisper_engine._cublas_available",
        lambda: False,
    )
    assert _select_device("auto") == ("cpu", "int8")


def test_select_device_cpu_policy_ignores_gpu(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.infrastructure.asr.whisper_engine._cuda_usable",
        lambda: True,
    )
    assert _select_device("cpu") == ("cpu", "int8")


def test_select_device_force_cpu() -> None:
    assert _select_device("auto", force_cpu=True) == ("cpu", "int8")


def test_cuda_runtime_error_detects_missing_cublas() -> None:
    err = RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
    assert _is_cuda_runtime_error(err) is True
    assert _is_cuda_runtime_error(RuntimeError("unrelated")) is False


def test_filter_drops_cyrillic_when_language_locked() -> None:
    assert filter_transcript("Мы молодец разве", "pt") == ""
    assert filter_transcript("Olá pessoal", "pt") == "Olá pessoal"


def test_filter_drops_hum_loops() -> None:
    assert filter_transcript("hum, hum, hum, hum, hum") == ""


def test_filter_drops_prompt_echo() -> None:
    assert filter_transcript("Do not invent phrases that were not said.") == ""
    assert filter_transcript("dont invent informations") == ""
    assert filter_transcript("contexto: ######") == ""
    assert filter_transcript("Olá pessoal", "pt") == "Olá pessoal"
    mixed = filter_transcript("contexto: ######. A aula começa agora.")
    assert mixed == "A aula começa agora."


def test_filter_collapses_live_phrase_loop() -> None:
    line = "de um tipo de espinoso" + ", de espinoso" * 22 + "."
    assert filter_transcript(line, "pt") == "de um tipo de espinoso."


def test_filter_collapses_two_and_three_word_loops() -> None:
    assert filter_transcript("ele disse vai lá vai lá vai lá vai lá e saiu") == "ele disse vai lá e saiu"
    three = "Então a gente vai, a gente vai, a gente vai, a gente vai fazer isso"
    assert filter_transcript(three) == "Então a gente vai fazer isso"


def test_filter_drops_text_that_is_only_a_loop() -> None:
    assert filter_transcript("de espinoso, de espinoso, de espinoso, de espinoso") == ""
    assert filter_transcript("obrigado obrigado obrigado obrigado obrigado") == ""


def test_filter_keeps_intentional_short_repeat() -> None:
    assert filter_transcript("Ficou muito, muito bom.", "pt") == "Ficou muito, muito bom."
    assert filter_transcript("não, não, não. Vamos de novo.") == "não, não, não. Vamos de novo."


def test_word_mode_keeps_first_copy_and_its_timestamps() -> None:
    tokens = [" de", " um", " tipo", " de", " espinoso,"] + [" de", " espinoso,"] * 5 + [" fim."]
    items = [SimpleNamespace(word=w, start=float(i), end=i + 0.5) for i, w in enumerate(tokens)]
    kept = _drop_loop_words(items)
    assert [i.word for i in kept] == [" de", " um", " tipo", " de", " espinoso,", " fim."]
    assert [i.start for i in kept] == [0.0, 1.0, 2.0, 3.0, 4.0, 15.0]


def test_filter_keeps_number_runs() -> None:
    assert filter_transcript("o IP é 10.10.10.10", "pt") == "o IP é 10.10.10.10"
    assert filter_transcript("1 2 1 2 1 2 1 2", "pt") == "1 2 1 2 1 2 1 2"


def test_window_with_real_speech_and_a_loop_keeps_the_speech() -> None:
    # faster-whisper 1.2.1 copia o compression_ratio da janela de 20 s para
    # todo segmento: a fala real chega com o mesmo 3.1 do laço.
    loop_text = "de um tipo de espinoso" + ", de espinoso" * 22 + "."
    texts = ["Bom dia a todos.", "Hoje vamos falar de plantas.", loop_text]
    segments = [
        SimpleNamespace(
            text=t, start=float(i), end=i + 1.0, words=None,
            no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=3.1,
        )
        for i, t in enumerate(texts)
    ]
    model = SimpleNamespace(transcribe=lambda *a, **k: (iter(segments), SimpleNamespace(language="pt")))
    engine = WhisperEngine("small", Path("."))
    engine._model = model
    out, _ = engine._decode(object(), language="pt", words=False)
    assert [text for _, _, text in out] == [
        "Bom dia a todos.",
        "Hoje vamos falar de plantas.",
        "de um tipo de espinoso.",
    ]
    assert _segment_is_speech(segments[0]) is True


def test_prompt_is_empty_so_whisper_cannot_echo_instructions() -> None:
    assert build_asr_prompt("pt") == ""
    assert build_asr_prompt("en") == ""
    assert build_asr_prompt("es") == ""
    assert build_asr_prompt("auto") == ""
    assert build_asr_prompt(None) == ""


def test_whisper_language_arg_auto_is_none() -> None:
    assert whisper_language_arg("auto") is None
    assert whisper_language_arg("pt") == "pt"


def test_catalog_detail_is_size_only(tmp_path, monkeypatch) -> None:
    from app.infrastructure.asr import whisper_engine
    from app.infrastructure.asr.whisper_engine import catalog_whisper_models

    models = tmp_path / "models"
    monkeypatch.setattr(whisper_engine, "whisper_search_roots", lambda primary: [primary])
    rows = catalog_whisper_models(models, "small")
    small = next(row for row in rows if row["id"] == "small")
    assert small["installed"] is False
    assert small["detail"] == ""
    assert "neste PC" not in str(small["label"])


def test_is_ready_requires_complete_marker(tmp_path, monkeypatch) -> None:
    from app.infrastructure.asr import whisper_engine
    from app.infrastructure.asr.whisper_engine import WhisperEngine

    models = tmp_path / "models"
    monkeypatch.setattr(whisper_engine, "whisper_search_roots", lambda primary: [primary])
    blob = models / "models--Systran--faster-whisper-small" / "snapshots" / "abc"
    blob.mkdir(parents=True)
    (blob / "model.bin").write_bytes(b"incomplete")
    engine = WhisperEngine("small", models)
    assert engine.is_ready() is False
    engine._mark_complete()
    assert engine.is_ready() is True
    assert engine._complete_marker().is_file()


def test_detects_whisper_in_other_app_dir(tmp_path, monkeypatch) -> None:
    from app.infrastructure.asr import whisper_engine
    from app.infrastructure.asr.whisper_engine import catalog_whisper_models, detect_installed_whisper

    primary = tmp_path / "dev-models"
    other = tmp_path / "prod-models"
    blob = other / "models--Systran--faster-whisper-medium" / "snapshots" / "abc"
    blob.mkdir(parents=True)
    (blob / "model.bin").write_bytes(b"ok")
    monkeypatch.setattr(whisper_engine, "whisper_search_roots", lambda primary: [primary, other])
    assert "medium" in detect_installed_whisper(primary)
    rows = catalog_whisper_models(primary, "small")
    medium = next(row for row in rows if row["id"] == "medium")
    assert medium["installed"] is True


def test_is_ready_when_model_lives_in_other_root(tmp_path, monkeypatch) -> None:
    from app.infrastructure.asr import whisper_engine
    from app.infrastructure.asr.whisper_engine import WhisperEngine

    primary = tmp_path / "dev-models"
    other = tmp_path / "prod-models"
    blob = other / "models--Systran--faster-whisper-small" / "snapshots" / "abc"
    blob.mkdir(parents=True)
    (blob / "model.bin").write_bytes(b"ok")
    monkeypatch.setattr(whisper_engine, "whisper_search_roots", lambda primary: [primary, other])
    engine = WhisperEngine("small", primary)
    assert engine.is_ready() is True
