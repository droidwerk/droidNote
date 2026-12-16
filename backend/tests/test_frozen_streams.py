"""Build sem console: sys.stdout/sys.stderr chegam None e o app não pode morrer por isso."""

from __future__ import annotations

import sys

from app.__main__ import ensure_std_streams


def test_missing_std_streams_get_a_null_sink(monkeypatch) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    ensure_std_streams()

    assert sys.stdout is not None
    assert sys.stderr is not None
    # O uvicorn chama isatty() nesses streams; o nulo tem que aguentar a chamada.
    assert isinstance(sys.stderr.isatty(), bool)
    sys.stdout.write("DROIDNOTE_READY ignorado\n")


def test_mixed_streams_keep_the_valid_one(monkeypatch) -> None:
    class Stream:
        def isatty(self) -> bool:
            return False

    err = Stream()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", err)

    ensure_std_streams()

    assert sys.stdout is not None
    assert sys.stderr is err


def test_existing_std_streams_are_kept(monkeypatch) -> None:
    class Stream:
        def isatty(self) -> bool:
            return False

    out, err = Stream(), Stream()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    ensure_std_streams()

    assert sys.stdout is out
    assert sys.stderr is err

