"""Hear with the Mac's Parakeet when the Mac is awake and its ear is running.

The listening Mac already holds Parakeet in memory (tools/ear/voice/hear.py,
on the Mac's own 127.0.0.1:8767) and runs it on Apple's graphics chip, about
ten times faster than this machine's processor can. So when sound arrives
here from an ear that can't hear for itself (the phone's, or a room ear on
a Linux machine), ear_hearing.py asks this file first, and uses this
machine's own Parakeet only when the Mac can't answer.

How it reaches the Mac: an ssh tunnel (`ssh -N -L`), from this machine's
127.0.0.1:8769 (TUNNEL_PORT) to the Mac's 127.0.0.1:8767. hear.py only takes
requests from its own machine, and through the tunnel that is what they are,
so nothing on the Mac changes. The tunnel is opened the first time it's
needed and kept up by ssh's own keepalives; if it drops, the next check
opens it again.

Never waits on a sleeping Mac. Whether the Mac can hear is checked in the
background and remembered for CHECK_SECONDS, so a request never stands
waiting for ssh to give up on a Mac that's asleep. It never wakes the Mac
either: a Mac that's asleep means this machine hears.

Which Mac: `ear_mac.json` in the data folder, {"ssh_host": "<an ssh host
alias>"}, plus "port" if hear.py isn't on 8767 and "tunnel_port" if 8769 is
taken here. No file, no Mac: everything is heard here. It touches

  ear_hearing.py   the caller: hear_on_mac() first, its own server after
  /var/tmp/exo-mac-hearing.log   what ssh says when the tunnel opens or fails

Prompt that produced this: "When the ear is running on my phone or my Linux,
and the Mac it usually runs on isn't available, make it such that the ear
software runs off of Lennox. Like the parakeet and stuff. Otherwise if the
Mac is on and listening I want it run off of there."
"""
from __future__ import annotations

import fcntl
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import store

LOG_PATH = Path("/var/tmp/exo-mac-hearing.log")
LOCK_PATH = Path("/var/tmp/exo-mac-hearing.lock")
TUNNEL_PORT = 8769
CHECK_SECONDS = 30.0          # how long an answer about the Mac is trusted
HEALTH_TIMEOUT = 1.5          # an awake Mac answers on the tailnet in well under this
HEAR_TIMEOUT = 10.0           # the Mac hears 30 s of sound in under a second

# What's known about the Mac, shared by every request in this worker.
_known = {"ready": False, "checked_at": 0.0, "checking": False, "why": "not checked yet"}
_known_lock = threading.Lock()
_checked = threading.Event()   # set each time a check finishes
FIRST_WAIT_SECONDS = 3.0


def _settings():
    """{"ssh_host", "port", "tunnel_port"} from ear_mac.json, or None when no
    Mac is set up."""
    try:
        data = json.loads((store.DATA_DIR / "ear_mac.json").read_text())
    except (OSError, ValueError):
        return None
    host = str(data.get("ssh_host") or "").strip()
    if not host:
        return None
    return {"ssh_host": host, "port": int(data.get("port") or 8767),
            "tunnel_port": int(data.get("tunnel_port") or TUNNEL_PORT)}


def _url(path: str) -> str:
    settings = _settings() or {}
    return f"http://127.0.0.1:{settings.get('tunnel_port', TUNNEL_PORT)}{path}"


def _health():
    """The Mac's hear.py's own health answer through the tunnel, or None."""
    try:
        with urllib.request.urlopen(_url("/health"), timeout=HEALTH_TIMEOUT) as response:
            return json.loads(response.read())
    except (OSError, ValueError):
        return None


def _open_tunnel(settings: dict):
    """Open the ssh tunnel to the Mac and wait (a few seconds at most) for it.

    The tunnel runs in its own session, so it outlives the web worker that
    opened it and every worker shares it; a lock keeps two from opening two.
    ExitOnForwardFailure makes a second one quit at once if the port is
    already held. The keepalives close it within about 30 s of the Mac going
    to sleep, so a stale tunnel never lingers."""
    with open(LOCK_PATH, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if _health() is not None:
            return
        with open(LOG_PATH, "a") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} opening the tunnel to {settings['ssh_host']}\n")
            log.flush()
            subprocess.Popen(
                ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                 "-o", "ExitOnForwardFailure=yes",
                 "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3",
                 "-L", f"127.0.0.1:{settings['tunnel_port']}:127.0.0.1:{settings['port']}",
                 settings["ssh_host"]],
                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                start_new_session=True)
        deadline = time.monotonic() + 6
        while _health() is None and time.monotonic() < deadline:
            time.sleep(0.3)


def _check():
    """Find out whether the Mac can hear right now, and remember the answer.

    Runs on a background thread (see mac_can_hear). The Mac's hear.py
    runs only while its ear does (it stops with its parent), so a ready
    answer from it means the Mac is awake and its ear is running."""
    try:
        ready, why = _ask_mac()
    except Exception as exc:    # an unexpected fault must not leave "checking" stuck on
        ready, why = False, f"checking the Mac failed ({exc!r})"
    with _known_lock:
        _known.update(ready=ready, why=why, checked_at=time.monotonic(), checking=False)
    _checked.set()


def _ask_mac():
    """(ready, why) for the Mac right now; opens the tunnel if it must."""
    settings = _settings()
    ready, why = False, "no Mac is set up (ear_mac.json)"
    if settings:
        health = _health()
        if health is None:
            _open_tunnel(settings)
            health = _health()
        if health is None:
            why = "the Mac didn't answer (asleep, away, or its ear isn't running)"
        elif not health.get("ready"):
            why = "the Mac's ear is up but its Parakeet is still loading"
        else:
            ready, why = True, "the Mac's ear is listening"
    return ready, why


def mac_can_hear() -> bool:
    """Whether sound sent now should go to the Mac. Never blocks.

    Gives the remembered answer at once, and when that answer is older than
    CHECK_SECONDS, starts a fresh check in the background for the next
    request. The one exception is the very first question a worker asks:
    with nothing known yet, it waits up to FIRST_WAIT_SECONDS, so that an
    awake Mac gets the first stretch too, instead of this machine loading
    its own model for nothing."""
    with _known_lock:
        first = _known["checked_at"] == 0.0
        stale = time.monotonic() - _known["checked_at"] > CHECK_SECONDS
        if stale and not _known["checking"]:
            _known["checking"] = True
            _checked.clear()
            threading.Thread(target=_check, daemon=True).start()
    if first:
        _checked.wait(FIRST_WAIT_SECONDS)
    with _known_lock:
        return _known["ready"]


def status() -> dict:
    """What's known about the Mac, for the setup page and the logs."""
    with _known_lock:
        return {"mac_ready": _known["ready"], "why": _known["why"]}


def hear_on_mac(sound: bytes):
    """The Mac's words for `sound` (16-bit samples, 16,000 a second), or None
    when the Mac can't hear now. A failure here forgets that the Mac was
    ready, so the next stretch goes straight to this machine's hearing
    instead of trying the Mac again."""
    if not mac_can_hear():
        return None
    request = urllib.request.Request(_url("/hear"), data=sound, method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(request, timeout=HEAR_TIMEOUT) as response:
            return str(json.loads(response.read()).get("text") or "").strip()
    except (OSError, ValueError) as exc:
        with _known_lock:
            _known.update(ready=False, why=f"the Mac stopped answering ({exc})",
                          checked_at=time.monotonic())
        return None
