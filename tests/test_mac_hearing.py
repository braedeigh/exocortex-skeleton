"""Hearing on the Mac first: mac_hearing.py sends sound to the listening Mac's
Parakeet while that Mac answers, and gives way to this machine's hearing the
moment it doesn't.

The "Mac" here is the Mac's real hearing server (tools/ear/voice/hear.py)
with a fake model, on a free local port that stands in for the tunnel's
end; opening the real ssh tunnel is replaced by doing nothing, since a test
must never reach a real machine.
"""
from __future__ import annotations

import json
import threading

import pytest

import mac_hearing
from tools.ear.voice import hear


@pytest.fixture
def mac(data_dir, monkeypatch):
    """A pretend listening Mac: hear.py with a fake model, set up in
    ear_mac.json as though the tunnel led to it."""
    listener = hear.Listener(lambda sound: f"the Mac heard {len(sound)} bytes")
    server = hear.make_server(listener, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (data_dir / "ear_mac.json").write_text(json.dumps(
        {"ssh_host": "pretend-mac", "tunnel_port": server.server_address[1]}))
    opened = []
    monkeypatch.setattr(mac_hearing, "_open_tunnel", lambda settings: opened.append(settings))
    monkeypatch.setattr(mac_hearing, "_known",
                        {"ready": False, "checked_at": 0.0, "checking": False, "why": ""})
    yield {"listener": listener, "server": server, "opened": opened}
    server.shutdown()
    server.server_close()


def _forget():
    """Make the remembered answer old, so the next question checks again."""
    mac_hearing._known["checked_at"] = 1.0


def test_an_awake_mac_hears_and_a_gone_one_gives_way_at_once(mac):
    sound = bytes(3200)
    assert mac_hearing.hear_on_mac(sound) == "the Mac heard 3200 bytes", \
        "the very first stretch waits for the check, so an awake Mac gets it"
    assert mac_hearing.status()["mac_ready"]

    # The Mac goes to sleep: the next stretch isn't lost, it comes back None
    # (so ear_hearing hears it here), and the Mac isn't tried again at once.
    mac["server"].shutdown()
    mac["server"].server_close()
    assert mac_hearing.hear_on_mac(sound) is None
    assert not mac_hearing.mac_can_hear() and not mac_hearing.status()["mac_ready"]


def test_a_mac_still_loading_is_not_used_and_one_that_loads_is_used_again(mac):
    mac["listener"].transcribe = None              # hear.py up, Parakeet still loading
    assert mac_hearing.hear_on_mac(bytes(320)) is None
    assert "loading" in mac_hearing.status()["why"]

    mac["listener"].transcribe = lambda sound: "ready now"
    _forget()
    mac_hearing.mac_can_hear()                     # starts the fresh check in the background
    mac_hearing._checked.wait(3)
    assert mac_hearing.hear_on_mac(bytes(320)) == "ready now"


def test_a_mac_that_does_not_answer_is_asked_for_through_a_new_tunnel(mac):
    port = mac["server"].server_address[1]
    mac["server"].shutdown()
    mac["server"].server_close()
    assert mac_hearing.hear_on_mac(bytes(320)) is None
    assert mac["opened"] == [{"ssh_host": "pretend-mac", "port": 8767, "tunnel_port": port}]
    assert "didn't answer" in mac_hearing.status()["why"]


def test_with_no_mac_set_up_nothing_is_tried(data_dir, monkeypatch):
    monkeypatch.setattr(mac_hearing, "_known",
                        {"ready": False, "checked_at": 0.0, "checking": False, "why": ""})
    monkeypatch.setattr(mac_hearing, "_open_tunnel",
                        lambda settings: pytest.fail("no Mac is set up, so no tunnel"))
    assert mac_hearing.hear_on_mac(bytes(320)) is None
    assert "no Mac" in mac_hearing.status()["why"]


# ---- a room ear on Linux, hearing through the exocortex ---------------------

@pytest.fixture
def lennox_hearing(monkeypatch):
    """This machine's own hearing server, with a fake model."""
    import config
    import ear_hearing
    listener = hear.Listener(lambda sound: "Lennox heard it")
    server = hear.make_server(listener, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "EAR_HEARING_PORT", server.server_address[1])
    monkeypatch.setattr(ear_hearing, "_start", lambda: pytest.fail("it is already running"))
    yield
    server.shutdown()
    server.server_close()


@pytest.fixture
def exocortex(data_dir, tmp_path, monkeypatch):
    """The real app's ear doors on a real port, so the room ear's own
    FastTranscriber can reach them the way it does from another machine."""
    from flask import Flask
    from werkzeug.serving import make_server
    from routes import ear as ear_route
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path / "stream"))
    app = Flask(__name__)
    ear_route.register(app)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{server.server_port}", "secret": ear_route._secret()}
    server.shutdown()


def _linux_ear(exocortex, tmp_path, secret=None):
    """A room ear on a machine with no voice venv, set up the way start_hearing
    leaves it, with Whisper as the backup that says so."""
    import argparse
    from tools.ear import ear as ear_tool

    class Whisper:
        def transcribe(self, samples): return "whisper"
    ear = argparse.Namespace(transcriber=ear_tool.FastTranscriber(Whisper), live=None)
    args = argparse.Namespace(url=exocortex["url"], secret=secret or exocortex["secret"],
                              hearing="parakeet", live_words=False, dry_run=False)
    ear_tool.VOICE_DIR = tmp_path / "no-voice-venv-here"
    ear_tool.start_hearing(ear, args)
    return ear.transcriber


def test_a_linux_ear_hears_on_the_mac_and_on_lennox_once_the_mac_sleeps(mac, lennox_hearing, exocortex, tmp_path, monkeypatch):
    from tools.ear import ear as ear_tool
    monkeypatch.setattr(ear_tool, "VOICE_DIR", ear_tool.VOICE_DIR)    # put it back afterwards
    fast = _linux_ear(exocortex, tmp_path)
    assert fast.url.endswith("/api/ear/hearing") and fast.ready()
    assert fast.transcribe([0.1] * 1600) == "the Mac heard 3200 bytes"

    mac["server"].shutdown()
    mac["server"].server_close()
    assert fast.transcribe([0.1] * 1600) == "Lennox heard it", "the Mac asleep: Lennox hears, not Whisper"


def test_a_linux_ear_with_the_wrong_secret_is_not_heard(mac, exocortex, tmp_path, monkeypatch):
    from tools.ear import ear as ear_tool
    monkeypatch.setattr(ear_tool, "VOICE_DIR", ear_tool.VOICE_DIR)
    fast = _linux_ear(exocortex, tmp_path, secret="wrong")
    assert not fast.ready() and fast.transcribe([0.1] * 1600) == "whisper"


def test_a_check_that_breaks_is_not_left_running_forever(mac, monkeypatch):
    """A fault while checking must still end the check, or this worker would
    never ask the Mac again."""
    ask_mac = mac_hearing._ask_mac
    monkeypatch.setattr(mac_hearing, "_ask_mac", lambda: 1 / 0)
    assert mac_hearing.hear_on_mac(bytes(320)) is None
    assert not mac_hearing._known["checking"] and "failed" in mac_hearing.status()["why"]
    monkeypatch.setattr(mac_hearing, "_ask_mac", ask_mac)
    _forget()
    mac_hearing.mac_can_hear()
    mac_hearing._checked.wait(3)
    assert mac_hearing.hear_on_mac(bytes(320)) == "the Mac heard 320 bytes", "the next check finds the Mac again"
