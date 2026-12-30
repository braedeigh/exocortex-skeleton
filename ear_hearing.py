"""Turn a stretch of the phone's sound into words: on the listening Mac when
it's awake, else on this machine.

routes/ear_phone.py calls hear() with the sound the phone sent. The words are
made by scripts/hearing_server.py, a separate process that holds the speech
model, so the model is loaded once (not in every web worker) and stays warm
between stretches. This file finds that server, starts it when it isn't
running, and waits for it to be ready.

Before any of that, each stretch is offered to the listening Mac
(mac_hearing.py): when the Mac is awake and its ear is running, its own
Parakeet hears it, much faster, and this machine's model is never loaded.
It touches

  mac_hearing.py                the Mac first; None from it means "hear here"

  config.py                     EAR_HEARING_PORT (where the server listens)
  scripts/hearing_server.py     the server itself; its output goes to
                                /var/tmp/exo-hearing.log
"""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import config
import mac_hearing

ROOT = Path(__file__).resolve().parent
LOG_PATH = Path("/var/tmp/exo-hearing.log")
LOCK_PATH = Path("/var/tmp/exo-hearing.lock")
START_WAIT_SECONDS = 120     # the very first start downloads the model


class HearingError(RuntimeError):
    """The words couldn't be made (the server wouldn't start, or failed)."""


def _url(path: str) -> str:
    return f"http://127.0.0.1:{config.EAR_HEARING_PORT}{path}"


def _health():
    """{"ready": bool} from the server, or None when nothing is listening."""
    try:
        with urllib.request.urlopen(_url("/health"), timeout=2) as response:
            return json.loads(response.read())
    except (OSError, ValueError):
        return None


def _start():
    """Start the server in its own session, so it outlives the web worker
    that started it. A lock keeps two workers from starting two at once."""
    with open(LOCK_PATH, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if _health() is not None:
            return
        python = ROOT / "venv" / "bin" / "python3"
        with open(LOG_PATH, "a") as log:
            subprocess.Popen([str(python if python.exists() else sys.executable),
                              str(ROOT / "scripts" / "hearing_server.py")],
                             stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True, cwd=str(ROOT))
        # Wait for the port to answer, so the next caller sees it starting.
        deadline = time.monotonic() + 10
        while _health() is None and time.monotonic() < deadline:
            time.sleep(0.3)


def ready() -> bool:
    """Whether a stretch sent now would be heard without waiting for a start:
    the Mac can hear, or this machine's model is loaded."""
    if mac_hearing.mac_can_hear():
        return True
    health = _health()
    return bool(health and health.get("ready"))


def warm():
    """Start the server if it isn't running, without waiting for it — the
    phone page calls this when it opens, so the model is loading while she
    gets ready to talk. Not when the Mac can hear: then nothing here is
    needed."""
    if mac_hearing.mac_can_hear():
        return
    if _health() is None:
        _start()


def hear(sound: bytes) -> str:
    """The words in `sound` (16-bit samples, 16,000 a second). Starts the
    server when it isn't running and waits while it loads the model.

    The Mac is asked first; only when it can't answer is this machine's
    server used (and started, if it must be)."""
    words = mac_hearing.hear_on_mac(sound)
    if words is not None:
        return words
    deadline = time.monotonic() + START_WAIT_SECONDS
    started = False
    while True:
        request = urllib.request.Request(_url("/hear"), data=sound, method="POST",
                                         headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return str(json.loads(response.read()).get("text") or "").strip()
        except urllib.error.HTTPError as exc:
            if exc.code != 503:          # 503 is "still loading": wait below
                raise HearingError(f"the hearing said {exc.code}") from exc
        except (urllib.error.URLError, ConnectionError):
            if not started:
                _start()
                started = True
        if time.monotonic() > deadline:
            raise HearingError("the hearing didn't start in time")
        time.sleep(0.5)
