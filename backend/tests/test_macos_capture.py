from __future__ import annotations

import sys
import threading
import time

import numpy as np
import pytest

from app.infrastructure.audio import macos_capture
from app.infrastructure.audio.macos_capture import MESSAGES, MacOsAudioCapture
from app.infrastructure.system import mic_usage
from app.infrastructure.system.mic_usage import MacMicUsage, mac_meeting_app_label

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="helper falso usa select em pipe")

FAKE_HELPER = """#!{python}
import json, sys, time
import numpy as np
if sys.argv[1] == "list":
    print(json.dumps({{
        "mic_permission": "{permission}",
        "microphones": [{{"id": "m1", "name": "Built-in Mic", "default": True}}],
        "outputs": [{{"id": "o1", "name": "Speakers", "default": True}}],
    }}))
    sys.exit()
level = 0.25 if sys.argv[1] == "mic" else 0.5
rate = int(sys.argv[-1])
while True:
    sys.stdout.buffer.write(np.full(rate // 20, level, np.float32).tobytes())
    sys.stdout.buffer.flush()
    time.sleep(0.05)
"""


def _install(tmp_path, monkeypatch, permission: str = "authorized") -> None:
    helper = tmp_path / macos_capture.HELPER_NAME
    helper.write_text(FAKE_HELPER.format(python=sys.executable, permission=permission))
    helper.chmod(0o755)
    monkeypatch.setenv("DROIDNOTE_NATIVE_DIR", str(tmp_path))


def test_lists_devices_and_mixes_mic_with_system(tmp_path, monkeypatch) -> None:
    _install(tmp_path, monkeypatch)
    capture = MacOsAudioCapture(16_000)
    assert [(d["id"], d["kind"], d["recommended"]) for d in capture.list_devices()] == [
        ("m1", "microphone", "false"),
        ("system", "loopback", "true"),
        ("o1", "loopback", "false"),
    ]
    mixed = threading.Event()

    def on_chunk(chunk) -> None:
        if chunk.loopback is not None and np.isclose(chunk.samples[-1], 0.75):
            mixed.set()

    capture.start(on_chunk)
    try:
        assert mixed.wait(10)
        assert capture.loopback_label == "Áudio do sistema"
    finally:
        started = time.monotonic()
        capture.stop()
    assert time.monotonic() - started < 2


def test_dead_microphone_keeps_recording_system_audio(tmp_path, monkeypatch) -> None:
    _install(tmp_path, monkeypatch)
    helper = tmp_path / macos_capture.HELPER_NAME
    # O helper do microfone morre logo; o do sistema segue entregando.
    helper.write_text(
        helper.read_text().replace(
            "level = ", 'if sys.argv[1] == "mic":\n    assert "--device" not in sys.argv\n    sys.exit(1)\nlevel = '
        )
    )
    capture = MacOsAudioCapture(16_000)
    heard = threading.Event()

    def on_chunk(chunk) -> None:
        if chunk.loopback is not None and np.isclose(chunk.samples[-1], 0.5):
            heard.set()

    capture.start(on_chunk)
    try:
        assert heard.wait(10)
        assert capture.live_warning == MESSAGES["pt"]["mic_lost"]
    finally:
        capture.stop()


def test_denied_microphone_is_a_localized_startup_error(tmp_path, monkeypatch) -> None:
    _install(tmp_path, monkeypatch, "denied")
    capture = MacOsAudioCapture(16_000, locale=lambda: "en")
    capture.start(lambda chunk: None)
    assert capture.startup_error() == MESSAGES["en"]["mic_denied"]
    assert capture.probe()["microphone"] is False


def test_missing_helper_does_not_raise(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DROIDNOTE_NATIVE_DIR", str(tmp_path))
    capture = MacOsAudioCapture(16_000)
    assert capture.list_devices() == []
    assert capture.probe()["supported"] is False


def test_mac_meeting_apps_and_mic_users(monkeypatch) -> None:
    assert mac_meeting_app_label("us.zoom.xos") == "Zoom"
    assert mac_meeting_app_label("com.google.Chrome.helper") == "Google Chrome"
    assert mac_meeting_app_label("app.droidnote.audiotap") is None
    monkeypatch.setattr(
        mic_usage,
        "run_helper",
        lambda command: [{"bundle": "com.apple.WebKit.GPU", "input": True}, {"bundle": "x", "input": True}],
    )
    [user] = MacMicUsage().snapshot()
    assert (user.app, user.in_use, user.browser) == ("Safari", True, True)
