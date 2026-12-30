#!/usr/bin/env python3
"""The ear — an always-on listener for the machine in the room. It hears speech,
transcribes it locally, and sends the words to the exocortex, where each one
becomes a journal card.

Runs on the listening machine (a Mac, in the first install), NOT on the server:
nothing in the Flask app imports this. It touches

  segmenter.py   decides when speech starts and stops (pure Python, tested)
  draft.py       holds utterances until the entry is done: "send it" or a
                 minute of quiet (pure, tested)
  wake.py        tells a "hey exo" command from a plain thought (pure, tested)
  window.py      the live page on this machine: the state, the entry being
                 spoken (which she can edit there), the words as they come,
                 what the ear says back, and whether each entry is in the journal
  popup.py       that page full screen in a window of its own, started beside
                 the listener; it pops up when she speaks and hides when done
  routes/ear.py  the server door it POSTs to — /api/ear/heard, shared secret

and keeps these files of its own under ~/.local/share/exo-ear/:

  heard.jsonl    every transcript, sent or not — the local copy of everything
  spool.jsonl    transcripts the server didn't take (offline); replayed later
  paused         touch this file to stop recording, remove it to resume
  quiet          exists = replies are shown, not read aloud (the page's switch)
  window_key     the key in the window's address, kept so an open page
                 finds the ear again after a restart
  ear.pid        the running ear's process number, so an install can stop it
  ear.log        what the installed ear prints (the app has no Terminal)

Flow, in one loop: microphone frames -> Segmenter -> an utterance -> Whisper
(faster-whisper, on this machine; no audio leaves it) -> wake.parse. A
"hey exo" command is sent at once and its reply spoken. Anything else joins
the Draft (draft.py): pauses don't end an entry; "send it" does, and the
exocortex answers out loud; a minute of silence does too, quietly. The ear
is deaf while it speaks, so it never transcribes its own voice. While she
talks, a second small model (LiveWords) gives the window rough words before
each pause; the window can edit the draft too, through the actions queue
the loop drains every frame. What the ear says is put in the window as
words timed at the voice's pace, so the page can play them. A light hook
(--light) runs a shell command on every state change so a bulb, a menu-bar
icon, or a Shortcut can show listening / hearing / drafting / thinking /
sent / saved / offline / paused.

`ear.py --install` makes it a process that is always running: a small app
("The Ear", so macOS has something to grant the microphone to) and a macOS
"launch agent" that opens it at login and again if it ever stops
(install_agent, near the bottom). `--uninstall` takes both away.

Run `ear.py --dry-run` first: it listens and prints transcripts without a
server, which is the whole first test. README.md has the install.

Prompt that produced this (technical part): "an audio capturing tool ... talk
out loud into it and record all of my thoughts as i have them"; "a different
machine"; "light up a light bulb or something to signal that it heard
something and maybe have commands with hey exo that aren't just recording";
"local whisper on my other machine".
"""
from __future__ import annotations

import argparse
import atexit
import importlib.util
import json
import os
import pathlib
import plistlib
import queue
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import draft as drafting  # noqa: E402
import segmenter as seg   # noqa: E402
import wake               # noqa: E402

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.03
FRAME_SAMPLES = int(SAMPLE_RATE * FRAME_SECONDS)

# Lines Whisper produces from silence or breath — it was trained on subtitles,
# so an empty room comes back as a sign-off. Dropped before they reach the
# journal; a real sentence that merely contains these words is unaffected.
HALLUCINATIONS = {
    "thank you.", "thank you", "thanks for watching.", "thanks for watching",
    "you", "you.", "bye.", "bye", ".", "the end.", "so", "um", "uh",
}


def state_dir() -> pathlib.Path:
    path = pathlib.Path(os.environ.get("EXO_EAR_HOME") or "~/.local/share/exo-ear").expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# The light: one shell command per state change.
# ---------------------------------------------------------------------------

class Light:
    """Show the ear's state to the room. `template` is a shell command with
    {state} in it, run detached on every change and never waited on — a Hue
    bulb, `shortcuts run "Exo {state}"`, anything. With no template it only
    prints, which is the dry-run light."""
    STATES = ("listening", "hearing", "drafting", "heard", "thinking", "sent", "saved", "offline", "paused")

    HOLD_SECONDS = {"sent": 2.0, "saved": 3.0, "offline": 3.0}

    def __init__(self, template: str | None, on_change=None):
        self.template = template
        self.on_change = on_change      # called with each new state (the window listens here)
        self.state = None
        self._held_until = 0.0

    def set(self, state: str):
        # A flash of green is no signal at all: "sent" and "offline" hold
        # for a moment before "listening" may replace them. "hearing" always
        # wins — she started talking again.
        if state == self.state:
            return
        if state == "listening" and time.monotonic() < self._held_until:
            return
        self._held_until = time.monotonic() + self.HOLD_SECONDS.get(state, 0.0)
        self.state = state
        print(f"[{_clock()}] ◉ {state}", flush=True)
        if self.on_change:
            self.on_change(state)
        if self.template:
            try:
                subprocess.Popen(
                    self.template.replace("{state}", shlex.quote(state)), shell=True,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                print(f"  light command failed: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Sending: the server door, with a spool for when it's unreachable.
# ---------------------------------------------------------------------------

def build_payload(heard: wake.Heard, heard_at: datetime, device: str, secret: str,
                  closed_by: str | None = None) -> dict:
    """What one entry or command looks like on the wire to /api/ear/heard.
    `closed_by` ("command" or "silence") says how an entry ended; the server
    only speaks back to one closed by command."""
    payload = {
        "secret": secret,
        "text": heard.text,
        "kind": heard.kind,
        "heard_at": heard_at.isoformat(timespec="seconds"),
        "device": device,
    }
    if closed_by:
        payload["closed_by"] = closed_by
    return payload


class Sender:
    """POST each utterance to the server; keep what it couldn't take.

    A thought lost because the laptop was asleep is the worst failure this
    tool can have, so a failed send goes to spool.jsonl and every later
    success first replays the spool, oldest first. The secret is added at
    send time, never written to the spool."""

    def __init__(self, url: str, secret: str, home: pathlib.Path, timeout: float = 8.0):
        self.url = url.rstrip("/") + "/api/ear/heard"
        self.reply_url = url.rstrip("/") + "/api/ear/reply"
        self.delete_url = url.rstrip("/") + "/api/ear/delete"
        self.secret = secret
        self.spool = home / "spool.jsonl"
        self.timeout = timeout

    def send(self, payload: dict, timeout: float | None = None) -> dict | None:
        """Returns the server's reply, or None when it couldn't be reached
        (the payload is then spooled). An entry that expects words back
        waits longer: the server is asking a model."""
        self.replay()
        reply = self._post(payload, timeout)
        if reply is None:
            self._spool(payload)
        return reply

    def poll_reply(self, pending: dict, device: str) -> dict | None:
        """Ask once whether the Keeper has answered: {done: False} or
        {done: True, reply}; None when the server can't be reached."""
        return self._post({**pending, "device": device}, url=self.reply_url)

    def delete_card(self, card: str) -> dict | None:
        """Ask the server to take one entry back out of the journal. Returns
        what it said, or None when it couldn't be reached — a delete is never
        spooled: nothing should be deleted later, from a queue, once she has
        stopped looking at the list she asked it from."""
        return self._post({"card": card}, url=self.delete_url)

    def replay(self) -> int:
        """Push spooled payloads through, stopping at the first failure so
        order holds. Returns how many got through."""
        if not self.spool.exists():
            return 0
        lines = [l for l in self.spool.read_text().splitlines() if l.strip()]
        sent = 0
        for line in lines:
            if self._post(json.loads(line)) is None:
                break
            sent += 1
        rest = lines[sent:]
        if rest:
            self.spool.write_text("\n".join(rest) + "\n")
        else:
            self.spool.unlink(missing_ok=True)
        return sent

    def _spool(self, payload: dict):
        kept = {k: v for k, v in payload.items() if k != "secret"}
        with self.spool.open("a") as fh:
            fh.write(json.dumps(kept) + "\n")

    def _post(self, payload: dict, timeout: float | None = None, url: str | None = None) -> dict | None:
        body = json.dumps({**payload, "secret": self.secret}).encode()
        req = urllib.request.Request(
            url or self.url, data=body, headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            # The server answered and refused: a wrong secret or an empty
            # text. Spooling it would just fail again forever, so say so.
            # Its own words are kept as well, so a refusal that she needs to
            # read — a card too old to take back — can be shown on the page.
            said = exc.read().decode(errors="replace")[:200]
            print(f"  server refused ({exc.code}): {said}", file=sys.stderr)
            try:
                message = str(json.loads(said).get("error") or "")
            except ValueError:
                message = ""
            return {"ok": False, "refused": exc.code, "message": message}
        except (urllib.error.URLError, TimeoutError, OSError):
            return None


# ---------------------------------------------------------------------------
# Transcribing: Whisper on this machine.
# ---------------------------------------------------------------------------

class Transcriber:
    def __init__(self, model_name: str, language: str, cpu_threads: int = 0):
        from faster_whisper import WhisperModel   # imported here: the server never needs it
        print(f"loading whisper model '{model_name}' (first run downloads it)…", flush=True)
        # cpu_threads 0 lets the library pick (all cores); the live words ask for fewer.
        self.model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads)
        self.language = language

    def transcribe(self, samples) -> str:
        import numpy as np
        audio = np.asarray(samples, dtype=np.float32)
        segments, _info = self.model.transcribe(
            audio, language=self.language, beam_size=1, vad_filter=True,
        )
        # Whisper's own guess of "no speech here" drops the breaths and
        # chair-creaks the loudness gate let through.
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.6 and s.text.strip()]
        return " ".join(parts).strip()


# ---------------------------------------------------------------------------
# Live words: a rough, fast transcript while she is still talking.
# ---------------------------------------------------------------------------

def _plain(word: str) -> str:
    return "".join(ch for ch in word.lower() if ch.isalnum() or ch == "'")


def settled_words(previous: list, current: list) -> list:
    """The words two passes in a row agree on, from the start — this is the
    "local agreement" rule for live transcripts. Whisper on half an utterance
    keeps changing its mind about the last few words; a word only counts as
    settled once the next pass says it too, so the word on screen doesn't
    wobble. Compared without capitals or punctuation; returned as `current`
    spells them."""
    count = 0
    for before, now in zip(previous, current):
        if _plain(before) != _plain(now):
            break
        count += 1
    return current[:count]


class LiveWords:
    """Transcribe the utterance in progress, off the listening loop.

    The loop calls offer() every frame while she is talking; about every
    EVERY_SECONDS it hands over a copy of the audio so far, unless the last
    pass is still running (then it skips: the loop never waits for this).
    A small model on its own thread transcribes it, and the settled words go
    to `show` (the window's draft.live). finish() is called when the
    utterance ends: anything still in flight for it is thrown away, and the
    real transcript (the big model, on the loop) is what goes in the entry."""

    EVERY_SECONDS = 0.8

    def __init__(self, transcriber, show, start: bool = True):
        self.transcriber = transcriber
        self.show = show
        self._lock = threading.Lock()
        self._jobs: "queue.Queue" = queue.Queue(maxsize=1)
        self._generation = 0          # which utterance; bumped by finish()
        self._previous: list = []
        self._busy = False
        self._opened_at = None        # when this utterance was first offered
        self._offered_at = 0.0
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    def offer(self, peek, now: float) -> bool:
        """Maybe start a pass. `peek` returns the audio so far (called only
        when a pass will actually start). Never blocks; True if one started."""
        if self._opened_at is None:
            self._opened_at = self._offered_at = now
            return False
        if self._busy or now - self._offered_at < self.EVERY_SECONDS:
            return False
        samples = peek()
        if not samples:
            return False
        self._busy = True
        self._offered_at = now
        self._jobs.put_nowait((self._generation, samples))
        return True

    def finish(self):
        """The utterance is over: forget it, and drop any pass still running."""
        with self._lock:
            self._generation += 1
            self._previous = []
            self._opened_at = None

    def step(self, block: bool = True):
        """Run one pass: transcribe, settle, show. The thread loops on this;
        a test calls it by hand."""
        generation, samples = self._jobs.get(block=block)
        try:
            text = self.transcriber.transcribe(samples)
        except Exception as exc:          # a failed pass must never stop the ear
            print(f"  live words failed: {exc}", file=sys.stderr)
            text = ""
        finally:
            self._busy = False
        with self._lock:
            if generation != self._generation:
                return                    # that utterance is already over
            current = text.split()
            shown = settled_words(self._previous, current)
            self._previous = current
            self.show(" ".join(shown))

    def _run(self):
        while True:
            self.step()


def worth_keeping(text: str) -> bool:
    """A transcript worth recording: not empty, not one of Whisper's
    silence sign-offs."""
    cleaned = text.strip().lower()
    return bool(cleaned) and cleaned not in HALLUCINATIONS


# ---------------------------------------------------------------------------
# The loop.
# ---------------------------------------------------------------------------

def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


DEFAULT_SPEECH_RATE = 185      # words per minute; `say` and the words on screen both keep this pace


def _say(text: str, voice: str | None = None, rate: int = DEFAULT_SPEECH_RATE):
    """Speak a reply, on machines that have `say` (macOS), at `rate` words
    a minute — the same pace the page plays the words at. Returns the
    running process so the loop can stay deaf until it ends, or None."""
    if not shutil.which("say"):
        print("  (no `say` on this machine: the reply is shown, not spoken)", flush=True)
        return None
    command = ["say", "-r", str(int(rate))] + (["-v", voice] if voice else []) + [text]
    return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Ear:
    """Everything one utterance passes through after the microphone: the
    transcriber, the draft, the sender, the light, the voice, the local log.
    Built once in listen(); handle_utterance / tick are the loop's two calls."""

    REPLY_TIMEOUT = 60.0      # a reply means a model call on the server
    KEEPER_WAIT = 150.0       # how long to wait for the Keeper before giving up out loud
    POLL_SECONDS = 2.0

    def __init__(self, args, home: pathlib.Path):
        self.args = args
        self.light = Light(args.light, on_change=self._show_state)
        self.heard_log = home / "heard.jsonl"
        self.quiet_flag = home / "quiet"     # exists = don't read replies out loud (the page's switch)
        self.transcriber = Transcriber(args.model, args.language)
        # The live words: a second, small model on two threads, so the words
        # on screen keep up without the laptop's fan and battery paying for it.
        self.live = None
        if getattr(args, "live_words", False):
            self.live = LiveWords(Transcriber(args.live_model, args.language, cpu_threads=2), self._show_live)
            print(f"live words: whisper '{args.live_model}', 2 threads", flush=True)
        self.sender = None if args.dry_run else Sender(args.url, args.secret, home)
        self.draft = drafting.Draft(timeout_seconds=args.draft_timeout,
                                    close_phrases=tuple(args.close_phrase) or drafting.DEFAULT_CLOSE_PHRASES)
        self.speaking = None      # the `say` process while the ear is talking
        self.awaiting = 0         # entries the Keeper has and hasn't answered yet
        self.window = None        # the live page (window.py); listen() opens it
        self.popup = None         # the pop-up window's process (popup.py), when there is one
        self.actions: "queue.Queue" = queue.Queue()   # buttons pressed in the window, done by the loop

    # --- state the loop asks about ---------------------------------------

    def is_speaking(self) -> bool:
        if self.speaking is not None and self.speaking.poll() is None:
            return True
        self.speaking = None
        return False

    def idle_state(self) -> str:
        # What the light shows between utterances. The loop sets this on every
        # frame, so a wait for the Keeper has to be answered here: set once
        # from the waiting thread, "thinking" was painted over a frame later
        # and a reply on its way looked like nothing happening. An open draft
        # still wins, because she is mid-entry and that is what she is doing.
        if self.draft.pending:
            return "drafting"
        return "thinking" if self.awaiting else "listening"

    def tick(self, now: float):
        """Every frame: has silence closed the entry?"""
        closed = self.draft.tick(now)
        if closed:
            self.send_entry(closed)

    # --- one utterance -----------------------------------------------------

    def handle_segment(self, segment, now: float):
        self.light.set("heard")
        text = self.transcriber.transcribe(segment.samples)
        if self.live:
            self.live.finish()
        seconds = segment.ended_at - segment.started_at
        if not worth_keeping(text):
            print(f"[{_clock()}] ({seconds:.1f}s, nothing worth keeping{': ' + text if text else ''})", flush=True)
            self._show_live("")
            return
        self.handle_utterance(text, now)

    def hear_live(self, cutter, now: float):
        """Every frame while she talks: let the live words take a look."""
        if self.live and cutter.listening:
            self.live.offer(cutter.peek, now)

    def drop_live(self):
        """An utterance was thrown away (paused mid-word): clear its live words."""
        if self.live:
            self.live.finish()
        self._show_live("")

    def handle_utterance(self, text: str, now: float):
        heard = wake.parse(text)
        if heard.kind == "command":
            print(f"[{_clock()}] command: {heard.text}", flush=True)
            self._show_live("")
            self.send_command(heard)
            return
        closed = self.draft.feed(text, now)
        self._show_draft(live="")       # the final words replace the live ones, in one picture
        if closed is None:
            print(f"[{_clock()}] + {text}", flush=True)
            return
        if not closed.text:
            print(f"[{_clock()}] (send it — but nothing is drafted)", flush=True)
            self.speak("Nothing to send.")
            return
        self.send_entry(closed)

    # --- sending -------------------------------------------------------------

    def send_command(self, heard: wake.Heard):
        """A "hey exo" command: sent at once, its reply spoken."""
        entry = self._log_entry(heard, closed_by=None)
        shown = self._show_entry(heard, closed_by=None)
        if self.sender:
            reply = self.sender.send(build_payload(heard, datetime.now(), self.args.device_name, self.args.secret),
                                     timeout=self.REPLY_TIMEOUT)
            entry["sent"] = bool(reply and reply.get("ok"))
            self._show_outcome(shown, entry, reply)
            self.light.set("sent" if entry["sent"] else "offline")
            if reply and reply.get("reply"):
                entry["reply"] = reply["reply"]      # kept, so it is still there after a restart
                self._show_change(shown, reply=reply["reply"])
                self.speak(reply["reply"], shown=shown)
        else:
            self.speak("Got it.", shown=shown)
        self._write_log(entry)

    def send_entry(self, closed: drafting.Closed):
        """A finished entry. Closed by command: wait for words and speak
        them. Closed by silence: save it and show the saved colour only."""
        heard = wake.Heard(kind="note", text=closed.text)
        print(f"[{_clock()}] entry ({closed.closed_by}): {closed.text}", flush=True)
        entry = self._log_entry(heard, closed_by=closed.closed_by)
        if closed.spoken is not None and closed.spoken != closed.text:
            entry["spoken"] = closed.spoken      # she edited it: keep what was heard too
        self._show_draft()
        shown = self._show_entry(heard, closed_by=closed.closed_by)
        if self.sender:
            if closed.closed_by == "command":
                self.light.set("thinking")
            payload = build_payload(heard, datetime.now(), self.args.device_name, self.args.secret,
                                    closed_by=closed.closed_by)
            reply = self.sender.send(payload, timeout=self.REPLY_TIMEOUT if closed.closed_by == "command" else None)
            entry["sent"] = bool(reply and reply.get("ok"))
            self._show_outcome(shown, entry, reply)
            if not entry["sent"]:
                self.light.set("offline")
            elif reply.get("pending"):
                # The Keeper has it and is thinking; the words come later.
                # Waited for off the loop, so she can keep talking meanwhile.
                self._show_change(shown, awaiting=True)
                threading.Thread(target=self.await_reply, args=(reply["pending"],),
                                 kwargs={"shown": shown}, daemon=True).start()
            elif closed.closed_by == "command":
                self.light.set("sent")
                entry["reply"] = reply.get("reply") or ""   # kept, as above
                self._show_change(shown, reply=reply.get("reply") or "")
                self.speak(reply.get("reply") or "Saved.", shown=shown)
            else:
                self.light.set("saved")
        else:
            self.light.set("sent" if closed.closed_by == "command" else "saved")
            if closed.closed_by == "command":
                self.speak("Got it.", shown=shown)
        self._write_log(entry)

    def await_reply(self, pending: dict, sleep=time.sleep, clock=time.monotonic, shown=None):
        """Poll the reply door until the Keeper has answered, then speak it.
        Gives up out loud after KEEPER_WAIT so the loop always closes; the
        reply still lands in the journal when it comes. While this runs the
        entry is counted in `awaiting`, which is what keeps the light on
        "thinking" (see idle_state)."""
        self.awaiting += 1
        self.light.set("thinking")
        print(f"[{_clock()}] the Keeper has it; the reply usually takes about half a minute. keep this running.", flush=True)
        try:
            deadline = clock() + self.KEEPER_WAIT
            while clock() < deadline:
                sleep(self.POLL_SECONDS)
                answer = self.sender.poll_reply(pending, self.args.device_name)
                if answer is None:
                    continue                 # unreachable for a moment; keep asking
                if answer.get("done"):
                    reply = answer.get("reply") or "Saved."
                    print(f"[{_clock()}] keeper: {reply}", flush=True)
                    self._show_change(shown, awaiting=False, reply=answer.get("reply") or "")
                    self._log_change(pending.get("card"), reply=answer.get("reply") or "")
                    self.light.set("sent")
                    self.speak(reply, shown=shown)
                    return
            self._show_change(shown, awaiting=False, late=True)
            self.light.set("sent")
            self.speak("The Keeper is still thinking. The answer will be in the journal.", shown=shown)
        finally:
            self.awaiting -= 1

    def aloud(self) -> bool:
        """Whether replies are read out loud: not with --no-speak, and not
        while the page's switch is off (the `quiet` file exists)."""
        return bool(self.args.speak) and not self.quiet_flag.exists()

    def speak(self, text: str, shown=None, warning: bool = False):
        """Say something: out loud when the switch is on, and on the page as
        words played at the voice's pace either way. `shown` is the entry it
        answers in the window's list. With the voice off the ear is not
        deaf, because there is nothing for it to hear. A warning (the
        microphone isn't allowed) is spoken unless --no-speak, switch or not."""
        rate = getattr(self.args, "speech_rate", DEFAULT_SPEECH_RATE)
        aloud = bool(self.args.speak) if warning else self.aloud()
        if aloud:
            self.speaking = _say(text, self.args.voice, rate)
        if self.window:
            self.window.set_speaking({"n": shown, "text": text, "started_at": time.time(),
                                      "words_per_minute": rate, "aloud": aloud})

    # --- the window ----------------------------------------------------------
    # Tell the live page (window.py) what just happened. Every one of these
    # does nothing when no window is open, so the ear runs the same without it.

    def _show_state(self, state: str):
        if self.window:
            self.window.set_state(state)

    def _show_aloud(self):
        if self.window:
            self.window.set_aloud(self.aloud())

    def _show_live(self, words: str):
        if self.window:
            self.window.set_live(words)

    def _show_draft(self, live: str | None = None, edit_id=None):
        """The entry being spoken, and the clock time a minute of quiet
        will save it. Called after every utterance, every edit or hold from
        the page, and when an entry closes."""
        if self.window:
            saves_at = time.time() + self.draft.timeout_seconds if self.draft.pending else None
            self.window.set_draft(self.draft.text, saves_at, parts=self.draft.parts, live=live, edit_id=edit_id)
            # Without a running pop-up window (popup.py needs pywebview, and
            # can stop), the next best thing: open the page in the browser
            # when she starts an entry and no page is open on it.
            if self.draft.pending and not self._popup_alive() and not self.window.watched():
                webbrowser.open(self.window.url)

    def _popup_alive(self) -> bool:
        """Whether the pop-up process is there and still running."""
        if self.popup is None:
            return False
        poll = getattr(self.popup, "poll", None)
        return poll is None or poll() is None

    def _show_entry(self, heard: wake.Heard, closed_by: str | None):
        """Put a finished entry in the window's list, marked as on its way.
        Returns its number there (None with no window) for the calls below."""
        if not self.window:
            return None
        return self.window.add_entry(kind=heard.kind, text=heard.text, closed_by=closed_by)

    def _show_change(self, shown, **fields):
        if self.window and shown is not None:
            self.window.update_entry(shown, **fields)

    def _show_outcome(self, shown, entry: dict, reply):
        """Say where the entry ended up: in the journal, kept on this machine
        because the server didn't answer, or refused. The same answer goes
        in the local log, so the window can say it again after a restart."""
        if reply is None:
            status = "waiting"
        elif not reply.get("ok"):
            status = "refused"
            entry["refused"] = True
        else:
            status = "sent"
        card = (reply or {}).get("id")
        entry["card"] = card         # which journal card it became: what a delete needs
        self._show_change(shown, status=status, card=card)
        # A send that got through pushed the kept ones through first (see
        # Sender.send), so an empty spool means nothing is waiting any more.
        spool = getattr(self.sender, "spool", None)
        if self.window and status == "sent" and spool is not None and not spool.exists():
            self.window.settle_waiting()

    def do_actions(self, now: float, paused_flag: pathlib.Path):
        """Do what was pressed or typed in the window. The page's requests
        arrive on another thread, so they are only queued there, each as
        (action, body); the loop calls this every frame and the draft is only
        ever touched from the loop."""
        while True:
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                return
            action, payload = action if isinstance(action, tuple) else (action, {})
            # Her typing: her words take the place of what she saw. A Send
            # that carries text is the same edit and then the close, in one
            # request, so a last change still on its way isn't lost.
            if action in ("edit", "send") and isinstance(payload.get("text"), str):
                self.draft.edit(payload["text"], self._seen(payload), now)
                self._show_draft(edit_id=payload.get("id"))
            if action == "send":
                closed = self.draft.close_now(now)
                if closed:
                    self.send_entry(closed)
            elif action == "hold":
                self.draft.touch(now)
                self._show_draft()
            elif action == "aloud-on":
                self.quiet_flag.unlink(missing_ok=True)
                self._show_aloud()
            elif action == "aloud-off":
                self.quiet_flag.touch()
                self._show_aloud()
            elif action == "pause":
                paused_flag.touch()
            elif action == "resume":
                paused_flag.unlink(missing_ok=True)
            elif action == "delete":
                # Off the loop: it is a request to the server, and the loop
                # must not stop listening while it waits for an answer.
                threading.Thread(target=self.delete_entry, args=(payload.get("n"),),
                                 daemon=True).start()

    def delete_entry(self, number):
        """Take one entry back out of the journal, asked for from the list on
        the page. The card it became was kept when it was sent (_show_outcome),
        and the server deletes the Keeper's answer to it along with it.

        It is only taken off the page once the server says it is really gone:
        a row that vanishes while the card is still in the journal is the one
        outcome worth avoiding, because she would have no way of knowing."""
        try:
            number = int(number)
        except (TypeError, ValueError):
            return
        entry = self.window.entry(number) if self.window else None
        if entry is None:
            return
        card = entry.get("card")
        if not card:
            # No card means one of two very different things, and they must
            # not be treated alike. An entry that never reached the journal
            # has nothing there to delete, so it just leaves the page. One
            # that did reach it but was written down before the ear kept card
            # ids cannot be found to delete, and saying it was deleted would
            # be a lie — the card would still be in the journal.
            if entry.get("status") in ("waiting", "refused"):
                self.window.remove_entry(number)
                print(f"[{_clock()}] removed an entry that never reached the journal", flush=True)
            else:
                self.window.update_entry(number, trouble=(
                    "This one was saved before the ear started keeping track of which card "
                    "an entry became, so it can't be deleted from here. It is still in the "
                    "journal, where you can delete it."))
                print(f"[{_clock()}] delete: entry {number} has no card id recorded; "
                      f"left in the journal", flush=True)
            return
        self.window.update_entry(number, status="deleting", trouble="")   # clear any earlier refusal
        answer = self.sender.delete_card(card) if self.sender else {"ok": True}
        if answer is None:
            self.window.update_entry(number, status=entry.get("status", "sent"),
                                     trouble="The server couldn't be reached. It is still in the journal.")
            print(f"[{_clock()}] delete: the server couldn't be reached; {card} is still in the journal", flush=True)
            return
        if not answer.get("ok"):
            self.window.update_entry(number, status=entry.get("status", "sent"),
                                     trouble=answer.get("message") or "The server refused to delete this one.")
            print(f"[{_clock()}] delete refused for {card}: {answer.get('message') or answer}", flush=True)
            return
        self.window.remove_entry(number)
        self._log_change(card, deleted=True)
        print(f"[{_clock()}] deleted from the journal: {card}", flush=True)

    @staticmethod
    def _seen(payload: dict) -> int:
        try:
            return int(payload.get("seen") or 0)
        except (TypeError, ValueError):
            return 0

    # --- the local record ----------------------------------------------------

    def _log_entry(self, heard: wake.Heard, closed_by: str | None) -> dict:
        entry = {"heard_at": datetime.now().isoformat(timespec="seconds"), "kind": heard.kind,
                 "text": heard.text, "sent": False}
        if closed_by:
            entry["closed_by"] = closed_by
        return entry

    def _write_log(self, entry: dict):
        with self.heard_log.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")

    def _log_change(self, card: str | None, **fields):
        """Record something that became true about an entry after it was
        written down — the Keeper's answer, which arrives a minute later, or
        that she deleted it. The log is only ever appended to, so this is a
        second line naming the journal card it is about, and reading the log
        folds those onto the entry (see earlier_entries). Without it the
        answers were gone at the next restart: the page came back showing
        every entry with nothing under it."""
        if not card:
            return               # nothing to key it to; it was never in the journal
        self._write_log({"heard_at": datetime.now().isoformat(timespec="seconds"),
                         "card": card, **fields})


def earlier_entries(heard_log: pathlib.Path, spool: pathlib.Path, limit: int = 20) -> list:
    """Today's entries from the local log, shaped for the window, so a
    restart doesn't open on an empty page. Where each one is comes from the
    log line, with one inference: a line marked unsent counts as in the
    journal once the spool is empty, because the spool is the only place an
    unsent entry waits and it is replayed whole, in order.

    The log is only ever appended to, so what became true about an entry
    afterwards — the Keeper's answer, or that she deleted it — is a later
    line naming the same journal card (see _log_change). Those are folded
    onto the entry here, and an entry she deleted is left out: both are why
    the page comes back the way she last saw it."""
    if not heard_log.exists():
        return []
    today = datetime.now().date().isoformat()
    nothing_waiting = not spool.exists()
    entries, by_card = [], {}
    for line in heard_log.read_text().splitlines():
        try:
            logged = json.loads(line)
            heard_at = datetime.fromisoformat(logged["heard_at"])
        except (ValueError, KeyError, TypeError):
            continue
        if heard_at.date().isoformat() != today:
            continue
        # A line with no words of its own is a later change to an entry
        # already written down, found by the card it became.
        if not logged.get("text"):
            entry = by_card.get(logged.get("card"))
            if entry is not None:
                entry.update({k: v for k, v in logged.items() if k not in ("heard_at", "card")})
            continue
        if logged.get("refused"):
            status = "refused"
        elif logged.get("sent") or nothing_waiting:
            status = "sent"
        else:
            status = "waiting"
        entry = {"kind": logged.get("kind", "note"), "text": logged["text"],
                 "closed_by": logged.get("closed_by"), "status": status, "at": heard_at.timestamp(),
                 "card": logged.get("card"), "reply": logged.get("reply") or ""}
        entries.append(entry)
        if entry["card"]:
            by_card[entry["card"]] = entry
    kept = [entry for entry in entries if not entry.pop("deleted", False)]
    return kept[-limit:]


def _report_popup_exit(process):
    """Say so in the log when the pop-up process stops: it should run as long
    as the ear does, so stopping at all means something went wrong (its own
    error, if any, is just above in the same log)."""
    code = process.wait()
    print(f"pop-up: stopped (exit code {code}); the page now opens in the browser instead", flush=True)


def open_window(ear: "Ear", args, home: pathlib.Path):
    """Start the live page and bring it up in the browser.

    The key in its address is kept in a file only this user can read, so the
    address is the same every run and a page left open from last time finds
    the ear again by itself. That is also why the browser is only opened if
    no page has connected after a few seconds: otherwise every restart would
    leave one more tab."""
    import window as windows   # here, not at the top: the tests' Ear never opens one

    key_file = home / "window_key"
    if not key_file.exists():
        key_file.touch(mode=0o600)
        key_file.write_text(windows.secrets.token_urlsafe(16))
    ear.window = windows.Window(ear.actions.put, port=args.window_port, device=args.device_name,
                                dry_run=args.dry_run, key=key_file.read_text().strip())
    if not args.dry_run:
        for entry in earlier_entries(ear.heard_log, home / "spool.jsonl"):
            ear.window.add_entry(**entry)
    ear._show_aloud()
    print(f"window: {ear.window.url}", flush=True)
    # The pop-up is a second process (popup.py) showing this page in a
    # window of its own, hidden until she speaks. It needs pywebview; where
    # that isn't installed the page opens in the browser instead (_show_draft).
    if importlib.util.find_spec("webview"):
        ear.popup = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve().parent / "popup.py"),
                                      ear.window.url])
        atexit.register(ear.popup.terminate)
        print(f"pop-up: started as process {ear.popup.pid}", flush=True)
        threading.Thread(target=_report_popup_exit, args=(ear.popup,), daemon=True).start()
    else:
        print("  (pywebview isn't installed, so the window opens in the browser; "
              "`./venv/bin/pip install -r requirements.txt` adds the pop-up)", flush=True)


# ---------------------------------------------------------------------------
# Always running: a macOS launch agent.
# ---------------------------------------------------------------------------

AGENT_LABEL = "org.exocortex.ear"
APP_NAME = "The Ear"


def app_info(executable: str) -> dict:
    """The app's description of itself, as macOS reads it. The one line
    that matters is the microphone sentence: macOS will only ask "may this
    use the microphone?" for an app that says why it wants it. A bare
    script run in the background is never asked, and is handed silence."""
    return {
        "CFBundleIdentifier": AGENT_LABEL,
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": executable,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSUIElement": True,     # no Dock icon: it is a listener, not a place to click
        "LSArchitecturePriority": ["arm64", "x86_64"],   # run native on an Apple chip, never through Rosetta
        "NSMicrophoneUsageDescription":
            "The Ear listens so that what you say out loud becomes a journal entry. "
            "The sound is turned into text on this Mac and never leaves it.",
    }


def launcher_script(python: str, script: str, arguments: list, environment: dict, log: str) -> str:
    """What the app runs: a few lines of shell that set the url and
    secret and then become the ear. The secret lives in this file (readable
    by this user only), not on a command line any program could list."""
    settings = {**environment, "PYTHONUNBUFFERED": "1",
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"}
    lines = ["#!/bin/sh"]
    lines += [f"export {name}={shlex.quote(value)}" for name, value in settings.items()]
    command = " ".join(shlex.quote(part) for part in [python, script] + list(arguments))
    lines.append(f"exec {command} >> {shlex.quote(log)} 2>&1")
    return "\n".join(lines) + "\n"


def stub_source(launcher: str) -> str:
    """A few lines of C that do one thing: become the launcher script. An
    app's main program has to be a real compiled program — on an Apple-chip
    Mac a script in that seat is refused ("cannot be opened", error -10669)
    — so this stands in the seat and hands straight over."""
    return (
        "#include <unistd.h>\n"
        "int main(void) {\n"
        f"    execl(\"/bin/sh\", \"sh\", {json.dumps(launcher, ensure_ascii=False)}, (char *)0);\n"
        "    return 127;\n"
        "}\n"
    )


def agent_plist(app_path: str, log: str) -> dict:
    """The launch agent's description, as launchd reads it: open the app at
    login, wait for it, and open it again if it ever stops. It goes through
    `open` so that macOS sees the app, and not launchd, as the one asking
    for the microphone."""
    return {
        "Label": AGENT_LABEL,
        "ProgramArguments": ["/usr/bin/open", "-W", "-g", app_path],   # -W wait for it, -g don't steal the screen
        "RunAtLoad": True,              # start at login
        "KeepAlive": True,              # start again if it ever stops
        "ThrottleInterval": 15,         # but not more than once every 15 seconds
        "ProcessType": "Interactive",   # it shows a window and listens live: don't throttle it
        "LimitLoadToSessionType": "Aqua",   # only in a logged-in desktop session, where the mic and screen are
        "StandardOutPath": log,         # if macOS refuses to open the app, its reason lands in the log
        "StandardErrorPath": log,
    }


def carried_arguments(argv: list) -> list:
    """The command line to run the installed ear with: what was typed, minus
    the install switch itself and minus the url and secret (those go in the
    launcher's settings, see launcher_script)."""
    kept, skip = [], False
    for argument in argv:
        if skip:
            skip = False
        elif argument in ("--url", "--secret"):
            skip = True
        elif argument == "--install" or argument.startswith(("--url=", "--secret=")):
            continue
        else:
            kept.append(argument)
    return kept


def installed_settings(launcher: str) -> tuple:
    """Read back what an installed launcher (launcher_script's output) was
    given: its `export NAME=value` settings and the options on its exec
    line. Returns (settings, arguments); both empty for anything else."""
    settings, arguments = {}, []
    for line in launcher.splitlines():
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if len(parts) == 2 and parts[0] == "export" and "=" in parts[1]:
            name, value = parts[1].split("=", 1)
            settings[name] = value
        elif parts and parts[0] == "exec" and ">>" in parts:
            arguments = parts[3:parts.index(">>")]        # after exec, python, ear.py
    return settings, arguments


def reuse_installed(args, launcher_path: pathlib.Path) -> list:
    """For a reinstall typed bare (`ear.py --install`): take the url and
    secret the installed ear already has when none were given, and return
    the options it was installed with, so an update keeps her settings."""
    try:
        settings, arguments = installed_settings(launcher_path.read_text())
    except OSError:
        return []
    if not args.url and settings.get("EXO_EAR_URL"):
        args.url = settings["EXO_EAR_URL"]
        print("using the url the installed ear already has", flush=True)
    if not args.secret and settings.get("EXO_EAR_SECRET"):
        args.secret = settings["EXO_EAR_SECRET"]
        print("using the secret the installed ear already has", flush=True)
    return arguments


def stop_running(home: pathlib.Path):
    """Stop the ear that is running now, if one is. listen() writes its
    process number to ear.pid; before trusting an old number, check that
    the process with it really is an ear."""
    pid_file = home / "ear.pid"
    try:
        pid = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        return
    running = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    if "ear.py" in running:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    pid_file.unlink(missing_ok=True)


def unload_agent(domain: str, wait_seconds: float = 10.0):
    """Take the old launch agent out of launchd and wait until it is really
    gone. The unload returns before the old ear has finished stopping, and
    loading the new one in that gap is refused."""
    target = f"{domain}/{AGENT_LABEL}"
    subprocess.run(["launchctl", "bootout", target], capture_output=True)
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if subprocess.run(["launchctl", "print", target], capture_output=True).returncode != 0:
            return          # launchd no longer knows it
        time.sleep(0.5)


def _agent_paths():
    plist_path = pathlib.Path("~/Library/LaunchAgents").expanduser() / f"{AGENT_LABEL}.plist"
    app_path = pathlib.Path("~/Applications").expanduser() / f"{APP_NAME}.app"
    return plist_path, app_path


def install_agent(args, argv: list, previous_arguments: list = ()) -> int:
    """Make the ear a process that is always running: build the little app,
    write the launch agent that keeps it open, and start it now. Running
    this again replaces the old one; typed with no other options, it keeps
    the options the old one had (`previous_arguments`, see reuse_installed)."""
    if sys.platform != "darwin":
        print("--install sets up a macOS app and launch agent; this machine isn't a Mac.", file=sys.stderr)
        return 1
    home = state_dir()
    log = home / "ear.log"
    plist_path, app_path = _agent_paths()
    domain = f"gui/{os.getuid()}"
    unload_agent(domain)
    stop_running(home)

    # The app: a folder macOS treats as one thing, holding its description
    # and the launcher. Built fresh each time so old settings never linger.
    shutil.rmtree(app_path, ignore_errors=True)
    (app_path / "Contents" / "MacOS").mkdir(parents=True)
    (app_path / "Contents" / "Resources").mkdir(parents=True)
    (app_path / "Contents" / "Info.plist").write_bytes(plistlib.dumps(app_info("ear")))
    launcher = app_path / "Contents" / "Resources" / "launch.sh"
    launcher.touch(mode=0o700)
    launcher.write_text(launcher_script(
        sys.executable, str(pathlib.Path(__file__).resolve()), carried_arguments(argv) or list(previous_arguments),
        {"EXO_EAR_URL": args.url, "EXO_EAR_SECRET": args.secret}, str(log)))
    launcher.chmod(0o700)
    # The app's main program: the compiled stand-in (see stub_source), built
    # here with the Mac's own compiler. The C file is not kept.
    program = app_path / "Contents" / "MacOS" / "ear"
    source = home / "ear_stub.c"
    source.write_text(stub_source(str(launcher)))
    built = subprocess.run(["cc", "-O1", "-o", str(program), str(source)], capture_output=True, text=True) \
        if shutil.which("cc") else None
    source.unlink(missing_ok=True)
    if built is None or built.returncode != 0:
        print("could not build the app's program: this needs Apple's command line tools "
              "(`xcode-select --install`).\n" + (built.stderr.strip() if built else "no C compiler found"),
              file=sys.stderr)
        return 1
    # Sign it "ad hoc" (no certificate, just a seal) where the tool exists:
    # macOS remembers a permission against the seal, so it is asked once
    # and not again after every reinstall of identical contents.
    if shutil.which("codesign"):
        subprocess.run(["codesign", "--force", "--sign", "-", str(app_path)], capture_output=True)

    plist_path.parent.mkdir(parents=True, exist_ok=True)
    plist_path.write_bytes(plistlib.dumps(agent_plist(str(app_path), str(log))))
    # Ask launchd to take it, a few times if need be: right after an unload
    # launchd can still be letting go of the old one and answers "Input/output
    # error" (its code 5) for a moment.
    for _attempt in range(5):
        started = subprocess.run(["launchctl", "bootstrap", domain, str(plist_path)], capture_output=True, text=True)
        if started.returncode == 0:
            break
        time.sleep(2.0)
    if started.returncode != 0:
        print(f"launchd would not start it: {started.stderr.strip() or started.stdout.strip()}", file=sys.stderr)
        return 1
    print(f"The ear is installed and running. It starts at login and restarts itself.\n"
          f"  macOS should now ask whether \"{APP_NAME}\" may use the microphone: allow it.\n"
          f"  (later: System Settings > Privacy & Security > Microphone > {APP_NAME})\n"
          f"  what it is doing:  tail -f {log}\n"
          f"  stop for good:     ./venv/bin/python3 ear.py --uninstall")
    return 0


def uninstall_agent() -> int:
    plist_path, app_path = _agent_paths()
    unload_agent(f"gui/{os.getuid()}")
    stop_running(state_dir())
    plist_path.unlink(missing_ok=True)
    shutil.rmtree(app_path, ignore_errors=True)
    print("The ear is stopped and will not start at login.")
    return 0


def listen(args):
    import sounddevice as sd

    home = state_dir()
    paused_flag = home / "paused"
    (home / "ear.pid").write_text(str(os.getpid()))    # so --install / --uninstall can stop this one
    # Stop tidily when something asks us to stop. launchd (and --install, and
    # --uninstall) stop the ear with SIGTERM, which by default kills the
    # process on the spot and skips every atexit handler — including the one
    # that stops the pop-up, so each restart left another pop-up running and
    # another Python in the Dock. Turning the signal into a normal exit runs
    # those handlers.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    ear = Ear(args, home)
    if args.window:
        open_window(ear, args, home)
    if ear.sender:
        replayed = ear.sender.replay()
        if replayed:
            print(f"replayed {replayed} spooled transcript(s)", flush=True)

    frames: "queue.Queue" = queue.Queue()

    def on_audio(indata, _frames, _time, status):
        if status:
            print(f"  audio: {status}", file=sys.stderr)
        frames.put(indata[:, 0].copy())

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="float32",
        blocksize=FRAME_SAMPLES, device=args.device, callback=on_audio,
    )
    with stream:
        # Listen to the room for a moment to set the loudness gate, unless
        # the threshold was given by hand.
        threshold = args.threshold
        if threshold is None:
            sample = [frames.get() for _ in range(int(1.5 / FRAME_SECONDS))]
            # A microphone macOS hasn't allowed doesn't fail: it hands over
            # perfect silence, and the ear would sit there hearing nothing
            # forever. A real room is never exactly zero, so say so out loud.
            if not any(frame.any() for frame in sample):
                print("the microphone is giving pure silence: macOS has probably not allowed this program to use it "
                      "(System Settings > Privacy & Security > Microphone).", flush=True)
                ear.speak("The ear can't hear. The microphone isn't allowed yet.", warning=True)
            threshold = seg.calibrate_threshold(sample)
            print(f"room noise measured; voice threshold {threshold:.4f}", flush=True)
        cutter = seg.Segmenter(
            sample_rate=SAMPLE_RATE, frame_seconds=FRAME_SECONDS, threshold=threshold,
            end_silence_seconds=args.silence, max_seconds=args.max_seconds,
        )
        ear.light.set("listening")
        print(f"listening. talk; pauses are fine; say \"send it\" to finish an entry, or wait "
              f"{int(args.draft_timeout)}s and it saves quietly. (ctrl-c stops; touch {paused_flag} to pause)", flush=True)
        # Say it plainly when we start up paused. A pause outlives a restart,
        # so the ear can come back at login recording nothing; said once here,
        # that is the first thing in the log instead of a lone "paused" line
        # among the states. The pop-up comes up for it too (popup.py, Popper).
        if paused_flag.exists():
            print(f"PAUSED: nothing is being recorded. Press Resume in the window, "
                  f"or delete {paused_flag}", flush=True)
        while True:
            frame = frames.get()
            now = time.monotonic()
            ear.do_actions(now, paused_flag)
            if paused_flag.exists():
                ear.light.set("paused")
                if cutter.flush() is not None:
                    ear.drop_live()
                continue
            # Deaf while talking: the reply would otherwise come straight
            # back in as her next utterance. Whatever she was mid-way through
            # when the voice began is closed and kept, not dropped.
            if ear.is_speaking():
                segment = cutter.flush()
                if segment is not None:
                    ear.handle_segment(segment, now)
                continue
            ear.tick(now)
            segment = cutter.feed(frame)
            ear.hear_live(cutter, now)
            ear.light.set("hearing" if cutter.listening else ear.idle_state())
            if segment is None:
                continue
            ear.handle_segment(segment, time.monotonic())
            ear.light.set(ear.idle_state())


def main(argv=None):
    parser = argparse.ArgumentParser(description="The ear: listen, transcribe locally, send to the exocortex.")
    parser.add_argument("--url", default=os.environ.get("EXO_EAR_URL", ""),
                        help="the exocortex, e.g. https://your-box.your-tailnet.ts.net (or env EXO_EAR_URL)")
    parser.add_argument("--secret", default=os.environ.get("EXO_EAR_SECRET", ""),
                        help="the shared secret from /api/ear/setup (or env EXO_EAR_SECRET)")
    parser.add_argument("--dry-run", action="store_true", help="listen and print only; no server")
    parser.add_argument("--model", default=os.environ.get("EXO_EAR_MODEL", "small"),
                        help="whisper model: tiny, base, small (default), medium")
    parser.add_argument("--language", default="en")
    parser.add_argument("--device", default=None, help="input device index or name (see --list-devices)")
    parser.add_argument("--device-name", default=os.environ.get("EXO_EAR_DEVICE_NAME", os.uname().nodename),
                        help="how this machine names itself to the server")
    parser.add_argument("--light", default=os.environ.get("EXO_EAR_LIGHT"),
                        help="shell command run on each state change, with {state} substituted")
    parser.add_argument("--threshold", type=float, default=None, help="voice loudness gate (default: measured from the room)")
    parser.add_argument("--silence", type=float, default=1.2, help="seconds of quiet that end an utterance")
    parser.add_argument("--max-seconds", type=float, default=30.0, help="longest utterance before it is cut")
    parser.add_argument("--draft-timeout", type=float, default=float(os.environ.get("EXO_EAR_DRAFT_TIMEOUT", 60)),
                        help="seconds of quiet after which an entry is saved without a reply (default 60)")
    parser.add_argument("--close-phrase", action="append", default=[],
                        help="a phrase that ends an entry and asks for a reply (repeatable; default: send it, that's it, done…)")
    parser.add_argument("--live-model", default=os.environ.get("EXO_EAR_LIVE_MODEL", "tiny"),
                        help="the small whisper model for the words shown while you talk (default tiny)")
    parser.add_argument("--no-live-words", dest="live_words", action="store_false",
                        help="don't show words while you talk; only at each pause")
    parser.add_argument("--voice", default=os.environ.get("EXO_EAR_VOICE"),
                        help="the macOS voice to speak with (`say -v '?'` lists them)")
    parser.add_argument("--no-speak", dest="speak", action="store_false",
                        help="never speak out loud (the page's 'Read replies aloud' switch can't turn it on)")
    parser.add_argument("--speech-rate", type=int, default=int(os.environ.get("EXO_EAR_SPEECH_RATE", DEFAULT_SPEECH_RATE)),
                        help=f"how fast replies are spoken and played on screen, words a minute (default {DEFAULT_SPEECH_RATE})")
    parser.add_argument("--no-window", dest="window", action="store_false",
                        help="don't open the live page in the browser")
    parser.add_argument("--window-port", type=int, default=int(os.environ.get("EXO_EAR_WINDOW_PORT", 8765)),
                        help="the port the live page is served on, this machine only (default 8765)")
    parser.add_argument("--install", action="store_true",
                        help="macOS: run the ear all the time (starts at login, restarts itself), with these same options")
    parser.add_argument("--uninstall", action="store_true", help="macOS: stop it and don't start it at login")
    parser.add_argument("--list-devices", action="store_true")
    args = parser.parse_args(argv)
    if args.uninstall:
        return uninstall_agent()

    if args.list_devices:
        import sounddevice as sd
        print(sd.query_devices())
        return 0
    typed = sys.argv[1:] if argv is None else list(argv)
    # Updating is `git pull` and then `ear.py --install` on its own: the
    # installed ear's url, secret and options are read back from its launcher.
    previous = reuse_installed(args, _agent_paths()[1] / "Contents" / "Resources" / "launch.sh") \
        if args.install else []
    if not args.dry_run and not (args.url and args.secret):
        parser.error("--url and --secret are needed (or --dry-run to listen without a server)")
    if args.install:
        if previous and not carried_arguments(typed):
            print("keeping the options it was installed with: " + " ".join(shlex.quote(a) for a in previous), flush=True)
        return install_agent(args, typed, previous)
    if args.device is not None and args.device.isdigit():
        args.device = int(args.device)
    try:
        listen(args)
    except KeyboardInterrupt:
        print("\nstopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
