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
  ear_notices.py the sessions waiting on her (the server's /api/ear/notices,
                 asked every half minute): what she has heard, a soft chime
                 every five minutes about the rest, and the words that read
                 them out, in Spark's voice
  modes.py       the conversations the ear can switch into ("hi house", "hey Spark"):
                 who answers, how long it listens after, how it ends (pure)
  window.py      the live page on this machine: the state, the entry being
                 spoken (which she can edit there), the words as they come,
                 what the ear says back, and whether each entry is in the journal
  popup.py       that page in a window of its own, started beside the
                 listener; it pops up when she speaks and hides when done — a
                 little panel on the right of the screen if she is at the
                 keyboard, the whole screen if she is away from it
  sounds.py      the ear's own sounds (chimes, a blip, a notice tap), made
                 from sine tones, and reading a sound's length and shape
  reply_stream.py  the player that starts the Keeper's reply while the rest of
                 it is still being made
  voice/hear.py  the hearing: a server on this machine that turns speech into
                 words, a few times a second while she talks. On a machine
                 that can't run it (Linux, a Mac without the voice venv) the
                 ear sends its sound to the exocortex instead, which hears it
                 with the Mac's Parakeet when that Mac is awake, else its own
                 (routes/ear.py /api/ear/hearing)
  voice/         the Keeper's own designed voice: its own venv (Python 3.11+),
                 and serve.py, a server on this machine started beside the
                 listener, that turns a reply into a wav (see voice/*.py)
  routes/ear.py  the server door it POSTs to — /api/ear/heard, shared secret

and keeps these files of its own under ~/.local/share/exo-ear/:

  heard.jsonl    every transcript, sent or not — the local copy of everything
  spool.jsonl    transcripts the server didn't take (offline); replayed later
  paused         touch this file to stop recording, remove it to resume
  quiet          exists = replies are shown, not read aloud, and no sounds
                 play (the page's switch)
  sounds/        the cue wavs, made on first need
  voice/         keeper.wav + keeper.json (the designed voice, design.py),
                 and replies/, the last few minutes of spoken replies
  window_key     the key in the window's address, kept so an open page
                 finds the ear again after a restart
  ear.pid        the running ear's process number, so an install can stop it
  ear.log        what the installed ear prints (the app has no Terminal)

Flow, in one loop: microphone frames -> Segmenter -> an utterance -> Parakeet
(voice/hear.py, or Whisper where that can't run; no audio leaves this machine)
-> wake.parse. A
"hey exo" command is sent at once and its reply shown. "Hi house" switches
the ear into a conversation with the house (modes.py, Ear.feed_mode): words
gather into a house entry until "send it", House answers in its own voice,
and the ear listens for the house a little longer before going back to
journaling; none of it goes in the journal. "Hey Spark" is coding mode, the
same way for about an hour: everything she says is Spark's until she says
"back to journaling" (or Spark understands she wants to), and an entry left
in a minute's quiet still goes to Spark, its reply shown, not read out.
Anything else joins
the Draft (draft.py): pauses don't end an entry; "send it" does, and the
Keeper answers out loud in its own voice (Voice; the Mac voice when that
can't answer); a minute of silence does too, quietly. The ear itself has no
voice: it speaks in sounds (Cues) — a chime when it is ready, a blip when it
starts hearing her, a chime when it goes to the Keeper, a done sound — and
its few words go on the page. The ear is deaf while the Keeper speaks, so
it never transcribes that voice; a sound never makes it deaf. While she
talks, LiveWords gives the window the words so far, before each pause; the window can edit the draft too, through the actions queue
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
import math
import os
import pathlib
import plistlib
import queue
import re
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import webbrowser
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import desktop            # noqa: E402
import draft as drafting  # noqa: E402
import ear_notices        # noqa: E402
import mac_window         # noqa: E402
import modes              # noqa: E402
import reply_stream       # noqa: E402
import segmenter as seg   # noqa: E402
import show               # noqa: E402
import sounds             # noqa: E402
import wake               # noqa: E402

VOICE_DIR = pathlib.Path(__file__).resolve().parent / "voice"   # the Keeper's voice: its own venv and server

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.03
FRAME_SAMPLES = int(SAMPLE_RATE * FRAME_SECONDS)

# What Whisper says when nobody is talking. It was trained largely on
# subtitles, so an empty room decodes to the most likely way a video ends —
# "Thanks for watching. I will see you next time." — and a cough comes back
# honestly transcribed as "Cough, cough, cough." Neither is a journal entry.
#
# Nothing here is a guess about confidence: Whisper is not unsure when it does
# this, it is confidently wrong, which is why the no_speech_prob gate in
# Transcriber lets it through. These are the two things such a transcript has
# that a real one doesn't — it is made of nothing but sign-off words, or it
# loops on one short phrase.

# Words that carry no entry by themselves. Deliberately tight: a word that
# turns up inside real sentences ("like", "please", "time") is left out, even
# though it appears in sign-offs, because the cost of the two mistakes is not
# equal. A cough left in the journal is noise she can see and delete; a real
# thought dropped is gone, and she would never know it had been.
FILLER_WORDS = {
    "thank", "thanks", "you", "your", "bye", "goodbye", "night", "cough",
    "coughs", "coughing", "ok", "okay", "oh", "so", "um", "uh", "mm", "hmm",
    "er", "ah", "eh", "yeah", "yep", "the", "end", "i", "its",
}

# Whole sentences Whisper produces from silence, with punctuation and capitals
# taken off. Matched as a whole sentence, never as a part of one, so a real
# sentence that happens to contain one of these is untouched.
SIGNOFF_SENTENCES = {
    "thanks for watching", "thank you for watching",
    "thanks for listening", "thank you for listening",
    "thanks for having me", "thank you so much", "thanks so much",
    "thank you very much", "thanks very much", "thanks a lot",
    "see you next time", "see you later", "see you soon",
    "i will see you next time", "ill see you next time",
    "we will see you next time", "well see you next time",
    "and i will see you next time", "and ill see you next time",
    "thats it", "thats it for today", "well thats it for today",
    "thats all for today", "thats all",
    "have a great night", "have a great day",
    "have a good night", "have a good day",
    "good night", "good day", "the end",
    "please subscribe", "dont forget to subscribe", "like and subscribe",
}

# A short sentence saying itself this many times is a loop, not speech.
LOOP_REPEATS = 3
LOOP_SENTENCE_WORDS = 3     # only short sentences count: real speech repeats long ones

_SENTENCE_SPLIT = re.compile(r"[.!?]+")
_SENTENCE_WORDS = re.compile(r"[^\w\s']+")


def _sentences(text: str) -> "list[list[str]]":
    """The text as sentences, each a list of plain lowercase words. Used by
    both rules below, so they always agree on where a sentence ends."""
    out = []
    for piece in _SENTENCE_SPLIT.split(text):
        # Apostrophes come off here, so "that's" and "thats" are one word and
        # the sets below need only the plain spelling. Whisper punctuates the
        # same sign-off both ways, and matching missed half of them.
        words = [word.replace("'", "")
                 for word in _SENTENCE_WORDS.sub(" ", piece.lower()).split()]
        words = [word for word in words if word]
        if words:
            out.append(words)
    return out


def _says_nothing(words: "list[str]") -> bool:
    """A sentence carrying no entry: every word is filler, or the whole
    sentence is one of Whisper's sign-offs."""
    return all(word in FILLER_WORDS for word in words) or " ".join(words) in SIGNOFF_SENTENCES


def _loops(sentences: "list[list[str]]") -> bool:
    """One short sentence said LOOP_REPEATS times or more — "Bye. Bye. Bye.
    Bye. Bye." Real speech does not repeat a three-word sentence five times;
    a model that has run out of audio does, every time."""
    counts = {}
    for words in sentences:
        if len(words) <= LOOP_SENTENCE_WORDS:
            key = " ".join(words)
            counts[key] = counts.get(key, 0) + 1
            if counts[key] >= LOOP_REPEATS:
                return True
    return False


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
    STATES = ("listening", "hearing", "drafting", "heard", "thinking", "sent", "saved", "offline", "paused",
              "house", "spark")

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
        self.notices_url = url.rstrip("/") + "/api/ear/notices"
        self.show_url = url.rstrip("/") + "/api/ear/show"
        self.secret = secret
        self.spool = home / "spool.jsonl"
        self.timeout = timeout

    # How long a show request may take: when her words name no session,
    # the server asks a small model, which takes about ten seconds.
    SHOW_TIMEOUT = 60.0

    def send(self, payload: dict, timeout: float | None = None, keep: bool = True) -> dict | None:
        """Returns the server's reply, or None when it couldn't be reached
        (the payload is then spooled, unless `keep` is False: a request to
        the house is never sent later, since lights shouldn't change unasked
        an hour on). An entry that expects words back waits longer: the
        server is asking a model."""
        self.replay()
        reply = self._post(payload, timeout)
        if reply is None and keep:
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

    def notices(self) -> dict | None:
        """{notices, sessions}: the sessions waiting on her and the active
        sessions' dots (the server's notices.py), or None when the server
        can't be reached or refused. Never spooled: an old list is worth
        nothing."""
        answer = self._post({}, url=self.notices_url)
        if not isinstance(answer, dict) or not isinstance(answer.get("notices"), list):
            return None
        sessions = answer.get("sessions")
        return {"notices": answer["notices"], "sessions": sessions if isinstance(sessions, list) else []}

    def show(self, text: str) -> dict | None:
        """Which page to open for "pull up my coding sessions", and what to
        say: {ok, what, url, say} (the server's ear_show.py), or None when
        the server can't be reached or refused. Never spooled: a page opened
        an hour late is worth nothing. It waits up to SHOW_TIMEOUT: when her
        words name no session, the server asks a small model to judge."""
        answer = self._post({"text": text}, timeout=self.SHOW_TIMEOUT, url=self.show_url)
        if not isinstance(answer, dict) or not answer.get("url"):
            return None
        return answer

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
# Transcribing: Parakeet, with Whisper behind it. Both on this machine.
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


class FastTranscriber:
    """Hear with Parakeet (voice/hear.py, a server beside the ear), and with
    Whisper only when that can't answer. Whisper is loaded the first time it
    is needed and let go when Parakeet is back, because this Mac hasn't the
    memory to keep both."""

    def __init__(self, make_whisper, url: str | None = None, timeout: float = 15.0):
        self._make_whisper = make_whisper
        self._whisper = None
        self.url = url                # set by start_hearing; None means Whisper
        self.timeout = timeout
        self.headers: dict = {}       # the secret, when the hearing is the exocortex's

    def ask(self, samples) -> str:
        """Parakeet's words for these samples (-1..1); raises if it can't."""
        try:
            import numpy as np        # only for speed: pcm16 also takes a plain list
            samples = np.asarray(samples, dtype=np.float32)
        except ImportError:
            pass
        sound = sounds.pcm16(samples)
        request = urllib.request.Request(self.url + "/hear", data=sound, method="POST",
                                         headers={"Content-Type": "application/octet-stream", **self.headers})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return str(json.loads(response.read().decode()).get("text") or "")

    def transcribe(self, samples) -> str:
        if self.url:
            try:
                text = self.ask(samples)
                self._whisper = None
                return text
            except Exception as exc:
                print(f"  hearing: no answer ({exc}); using Whisper for this one", flush=True)
        if self._whisper is None:
            self._whisper = self._make_whisper()
        return self._whisper.transcribe(samples)

    def ready(self) -> bool:
        try:
            request = urllib.request.Request(self.url + "/health", headers=self.headers)
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return bool(json.loads(response.read().decode()).get("ready"))
        except Exception:
            return False


class LiveHearing:
    """The same Parakeet for the words while she talks. It never falls back:
    a missed pass costs nothing, since the final words come separately."""

    def __init__(self, fast: FastTranscriber):
        self._fast = fast

    def transcribe(self, samples) -> str:
        return self._fast.ask(samples)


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

    def __init__(self, transcriber, show, start: bool = True, every: float | None = None, eager: bool = False):
        self.transcriber = transcriber
        self.every = every or self.EVERY_SECONDS
        # Eager, for a model that seldom changes its mind: show every word but
        # the last, which may be only half said, without waiting for a second pass.
        self.eager = eager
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
        if self._busy or now - self._offered_at < self.every:
            return False
        # Less than a second of sound is guessed at ("Mm-hmm"), and eager
        # shows a guess at once.
        if self.eager and now - self._opened_at < 1.0:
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
            if self.eager:
                shown = current[:max(len(shown), len(current) - 1)]
            self._previous = current
            self.show(" ".join(shown))

    def _run(self):
        while True:
            self.step()


def level_of(rms: float, threshold: float) -> float:
    """A frame's loudness as the page's wave draws it, 0..1: nothing at the
    voice threshold (the room's own noise stays flat), 1 at twenty times
    it, on a log scale the way ears hear loudness."""
    if rms <= threshold or threshold <= 0:
        return 0.0
    return round(min(1.0, math.log10(rms / threshold) / math.log10(20.0)), 3)


def worth_keeping(text: str) -> bool:
    """A transcript worth recording: not empty, and not Whisper talking to
    itself in a quiet room.

    It drops an utterance only when the WHOLE of it says nothing — every
    sentence filler or a sign-off, or one short sentence on a loop. A single
    real sentence anywhere keeps the lot, because half an entry is worse than
    a messy one: she can see and delete a cough, but she cannot know about a
    thought that was never written down.

    Prompt that produced this: entries reading "Cough, cough, cough, cough."
    and "Thanks for watching. I will see you next time." were reaching the
    journal, about a third of everything saved."""
    sentences = _sentences(text)
    if not sentences:
        return False
    if _loops(sentences):
        return False
    return not all(_says_nothing(words) for words in sentences)


# ---------------------------------------------------------------------------
# The loop.
# ---------------------------------------------------------------------------

def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


DEFAULT_SPEECH_RATE = 185      # words per minute; `say` and the words on screen both keep this pace
DEFAULT_HOUSE_MAC_VOICE = "Moira"   # House's Mac voice until its own is designed: a low woman's voice, unlike the Keeper's
DEFAULT_SPARK_MAC_VOICE = "Karen"   # Spark's until its own is designed: a bright one, unlike the Keeper's or House's
LEVELS_PER_SECOND = 20         # how finely a reply's loudness shape is sent to the page


def _say(text: str, voice: str | None = None, rate: int = DEFAULT_SPEECH_RATE):
    """Speak in the plain Mac voice, straight out (no file), at `rate` words
    a minute. It is the Keeper's last
    fallback when no sound file could be made. Returns the running process
    so the loop can stay deaf until it ends, or None."""
    if not shutil.which("say"):
        print("  (no `say` on this machine: the reply is shown, not spoken)", flush=True)
        return None
    command = ["say", "-r", str(int(rate))] + (["-v", voice] if voice else []) + [text]
    return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Keeping the sound of what she said.
AUDIO_BITRATE = 24000      # aac bits a second: speech stays clear, a minute is about 180KB
_said_no_afconvert = False


def save_entry_audio(home: pathlib.Path, chunks: list, rate: int, when=None):
    """Keep what she actually said for one finished entry: the utterances that
    went into it, joined, under audio/<date>/<time>.

    The point is that the transcript is a guess and the recording isn't — it
    is what settles a word the ear heard wrong, and it is the only way to tell
    a real cough from Whisper inventing one. Only the utterances that became
    the entry are kept: the ones worth_keeping threw away are not recorded.

    Returns the file written, or None when there was nothing to write.

    Prompt that produced this: "i am also wanting it to save audio as well
    from when i'm speaking"."""
    samples = []
    for chunk in chunks:
        samples.extend(chunk)
    if not samples:
        return None
    when = when or datetime.now()
    folder = home / "audio" / when.strftime("%Y-%m-%d")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        wav = folder / (when.strftime("%H-%M-%S") + ".wav")
        sounds.write_wav(wav, samples, rate)
    except OSError as exc:
        print(f"  (couldn't keep the sound of that entry: {exc})", flush=True)
        return None
    return _squeeze(wav)


def _squeeze(wav: pathlib.Path):
    """The wav as a much smaller m4a, with the wav deleted — the Mac's own
    `afconvert`, about a twelfth the size with speech still clear. Where there
    is no afconvert, or it refuses, the wav stays and says so: a silent
    fallback here would fill the disk twelve times faster without a word."""
    global _said_no_afconvert
    if not shutil.which("afconvert"):
        if not _said_no_afconvert:
            _said_no_afconvert = True
            print("  (no `afconvert` here: entry sound stays as wav, about twelve "
                  "times the size)", flush=True)
        return wav
    small = wav.with_suffix(".m4a")
    done = subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", str(AUDIO_BITRATE),
                           str(wav), str(small)], capture_output=True, text=True)
    if done.returncode != 0 or not small.exists():
        print(f"  (afconvert wouldn't squeeze {wav.name}: "
              f"{(done.stderr or '').strip()[:120]}; keeping the wav)", flush=True)
        return wav
    wav.unlink()
    return small


_said_no_afplay = False


def _play_file(path) -> "subprocess.Popen | None":
    """Play a sound file with macOS `afplay`, without waiting for it.
    Returns the running process, or None where there is no afplay (said in
    the log once)."""
    global _said_no_afplay
    if not shutil.which("afplay"):
        if not _said_no_afplay:
            _said_no_afplay = True
            print("  (no `afplay` on this machine: sounds and the Keeper's voice are not played)", flush=True)
        return None
    return subprocess.Popen(["afplay", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _play_stream(rate: int) -> "subprocess.Popen | None":
    """Start the player that speaks sound as it is fed to it (reply_stream.py).
    Its standard input takes 16-bit samples; it runs until they are played."""
    try:
        return subprocess.Popen([sys.executable, str(pathlib.Path(reply_stream.__file__).resolve()), str(rate)],
                                stdin=subprocess.PIPE)
    except OSError as exc:
        print(f"  keeper voice: the player wouldn't start ({exc}); playing the reply once it is whole", flush=True)
        return None


def words_per_minute(text: str, seconds: float) -> float:
    """The pace of a sound that says `text` in `seconds`, so the page plays
    the words in step with the voice whatever its speed."""
    words = len(text.split())
    if seconds <= 0 or not words:
        return float(DEFAULT_SPEECH_RATE)
    return round(words / seconds * 60.0, 1)


class Voice:
    """The Keeper's voice: turn a reply into sound.

    First choice is the designed voice, asked of voice/serve.py over
    127.0.0.1 (`server_url`, set when listen() has started it), which sends
    the sound while it is still making it (open_stream). If that is off, not
    running, or silent for `timeout` seconds, the reply is made with the
    Mac's own `say` instead (mac), in `mac_voice`, and the log says why.
    Either way the sound ends up in a file, so its length and loudness shape
    can be read (the page plays the words and the background wave from
    them)."""

    KEEP_SECONDS = 600.0      # old reply files are deleted after ten minutes

    def __init__(self, home: pathlib.Path, server_url: str | None = None, timeout: float = 20.0,
                 mac_voice: str | None = None, rate: int = DEFAULT_SPEECH_RATE):
        self.folder = home / "voice" / "replies"
        self.server_url = server_url
        self.timeout = timeout
        self.mac_voice = mac_voice
        self.rate = rate
        self._made = 0

    def warm(self):
        """Tell the voice a reply is coming, so it is ready when the words
        are. Only a nudge: if it can't be reached the reply will say so."""
        if self.server_url:
            try:
                urllib.request.urlopen(self.server_url.rstrip("/") + "/warm", timeout=2.0).close()
            except Exception:
                pass

    def open_stream(self, text: str, voice: str = "keeper"):
        """Ask the designed voice named `voice` ("keeper", "house", "spark") for
        `text` as it is being made. Returns (samples a second, the pieces of
        16-bit sound); raises if the first sound doesn't come in time."""
        request = urllib.request.Request(self.server_url.rstrip("/") + "/speak",
                                         data=json.dumps({"text": text, "stream": True, "voice": voice}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        response = urllib.request.urlopen(request, timeout=self.timeout)

        def pieces():
            # A sample is two bytes, and the network may cut one in half: the
            # odd byte waits for its other half.
            left = b""
            with response:
                while True:
                    got = response.read1(65536)
                    if not got:
                        return
                    got = left + got
                    whole = len(got) - len(got) % 2
                    left = got[whole:]
                    yield got[:whole]
        return int(response.headers["X-Sample-Rate"]), pieces()

    def keep(self, sound: bytes, rate: int) -> pathlib.Path:
        """Save a finished reply as a wav among the last few minutes' ones."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self._tidy()
        path = self._new_file()
        sounds.write_wav(path, [value / 32767 for value in struct.unpack(f"<{len(sound) // 2}h", sound)], rate)
        return path

    def mac(self, text: str, mac_voice: str | None = None) -> dict | None:
        """The reply in a Mac voice (`mac_voice`, else this Voice's own),
        written to a wav (16-bit, 22 kHz)."""
        mac_voice = mac_voice or self.mac_voice
        self.folder.mkdir(parents=True, exist_ok=True)
        self._tidy()
        if not shutil.which("say"):
            return None
        path = self._new_file()
        command = (["say", "-r", str(int(self.rate)), "-o", str(path), "--file-format=WAVE",
                    "--data-format=LEI16@22050"] + (["-v", mac_voice] if mac_voice else []) + [text])
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=30)
            if done.returncode != 0:
                raise OSError(done.stderr.strip() or f"exit code {done.returncode}")
            return {"path": path, "seconds": sounds.duration(path), "how": "mac"}
        except Exception as exc:
            print(f"  mac voice: could not render to a file ({self.why(exc)})", flush=True)
            return None

    @staticmethod
    def why(exc: Exception) -> str:
        if isinstance(exc, urllib.error.HTTPError):
            return f"the voice server answered {exc.code}"
        if isinstance(exc, (TimeoutError,)) or "timed out" in str(exc):
            return "the voice server took too long"
        if isinstance(exc, urllib.error.URLError):
            return f"the voice server isn't answering ({exc.reason})"
        return f"{type(exc).__name__}: {exc}"

    def _new_file(self) -> pathlib.Path:
        self._made += 1
        return self.folder / f"reply-{int(time.time() * 1000)}-{self._made}.wav"

    def _tidy(self):
        cutoff = time.time() - self.KEEP_SECONDS
        for old in self.folder.glob("reply-*.wav"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except OSError:
                pass


class Cues:
    """The ear's own sounds (sounds.py makes them): it speaks in these, not
    in a voice. play(name) plays one through afplay without waiting and
    returns how long it lasts (0 if it didn't play). A cue never makes the ear deaf: it is short and
    quiet, and the blip plays while she is still talking, so it is not
    `Ear.speaking`. `allowed()` is asked every time, so the page's
    Read-aloud switch silences the cues at once."""

    def __init__(self, folder: pathlib.Path, allowed):
        self.folder = folder
        self.allowed = allowed

    def play(self, name: str) -> float:
        """Play a cue; returns how long it lasts in seconds, 0 if it didn't play."""
        if not self.allowed():
            return 0.0
        try:
            path = sounds.make_cue(name, self.folder)
        except OSError as exc:
            print(f"  sound '{name}' could not be made ({exc})", flush=True)
            return 0.0
        return sounds.duration(path) if _play_file(path) is not None else 0.0


class Ear:
    """Everything one utterance passes through after the microphone: the
    transcriber, the draft, the sender, the light, the voice, the local log.
    Built once in listen(); handle_utterance / tick are the loop's two calls."""

    REPLY_TIMEOUT = 60.0      # a reply means a model call on the server
    KEEPER_WAIT = 150.0       # how long to wait for the Keeper before giving up out loud
    POLL_SECONDS = 0.5        # how often the server is asked whether the Keeper has answered

    def __init__(self, args, home: pathlib.Path):
        self.args = args
        self.light = Light(args.light, on_change=self._on_state)
        self.quiet_flag = home / "quiet"     # exists = don't read replies out loud (the page's switch)
        self.cues = Cues(home / "sounds", self.cues_allowed)
        self._previous_state = None
        self._thinking_chimed = False   # the thinking chime plays once per wait, never on a loop
        self._breath_at = None          # loop clock time of the next soft thinking breath (None: not waiting)
        self._chime_owed = True         # the listening chime is owed at startup (see maybe_chime)
        self._last_chime = None
        self._was_paused = False
        self._cue_until = 0.0           # a chime is playing until then (see cue_playing)
        self.home = home
        self.heard_log = home / "heard.jsonl"
        self._entry_audio: list = []    # the sound of each utterance in the open entry
        # Parakeet when it can run here (start_hearing turns it on), else Whisper.
        self.transcriber = FastTranscriber(lambda: Transcriber(args.model, args.language))
        self.live = None          # the words while she talks; start_hearing sets it
        self.sender = None if args.dry_run else Sender(args.url, args.secret, home)
        self.draft = drafting.Draft(timeout_seconds=args.draft_timeout,
                                    close_phrases=tuple(args.close_phrase) or drafting.DEFAULT_CLOSE_PHRASES)
        self._voice_windows: list = []   # [started, ended or None] for each time a voice played (heard_itself)
        self.speaking = None      # the process playing the Keeper's voice (or the Mac's), while it talks
        self.voice = Voice(home, timeout=getattr(args, "voice_timeout", 20.0),
                           mac_voice=getattr(args, "keeper_voice", None) or args.voice,
                           rate=getattr(args, "speech_rate", DEFAULT_SPEECH_RATE))
        self.awaiting = 0         # entries the Keeper (or House) has and hasn't answered yet
        # The conversation the ear is in other than journaling (modes.py),
        # or None. While it is set, everything she says is for that mode.
        self.mode = None
        self.mode_draft = self._new_mode_draft()
        self._mode_open = False         # a mode entry is open (woken, not yet sent)
        self._mode_last = 0.0           # when she last said something into it
        self.follow_up_until = None     # the loop clock time the after-reply listening ends
        self._follow_up_owed = False    # a mode reply is on its way or playing: listen once it ends
        self._leave_owed = False        # the fairy's reply said "back to the journal": go once it has played
        self._held = []                 # replies that came while she talked: (text, shown, speaker), read once she's quiet
        self._quiet_send = False        # the open mode entry began while a reply was coming: quiet sends it
        self.house_mac_voice = getattr(args, "house_voice", None) or DEFAULT_HOUSE_MAC_VOICE
        self.spark_mac_voice = getattr(args, "spark_voice", None) or DEFAULT_SPARK_MAC_VOICE
        self.window = None        # the live page (window.py); listen() opens it
        self.popup = None         # the pop-up window's process (popup.py), when there is one
        self.actions: "queue.Queue" = queue.Queue()   # buttons pressed in the window, done by the loop
        self._levels: list = []         # her voice's loudness since the last send to the page
        self._level_open = False
        self._level_sent = 0.0
        # The sessions waiting on her (ear_notices.py): the newest list the
        # poll thread fetched (taken up by the loop), and what she has heard.
        self.bell = ear_notices.Bell(home / "notices_heard.json")
        self._fresh_notices = None
        self._fresh_sessions = None     # the active sessions' dots, for the page only
        self.notices_quiet_flag = home / "notices_quiet"   # exists = the page's Silence switch is on
        self._notices_sounding = False   # what the page was last told about notices_sound

    # --- state the loop asks about ---------------------------------------

    ECHO_TAIL = 0.6     # seconds after a voice stops that the room (and the sound card) still carry it

    @property
    def speaking(self):
        return self._speaking

    @speaking.setter
    def speaking(self, process):
        # Remember when each voice began, so sound recorded while it played
        # is known as its own however late the loop reads it (heard_itself).
        self._speaking = process
        if process is not None:
            self._voice_windows = [w for w in self._voice_windows if w[1] is None or w[1] > time.monotonic() - 30]
            self._voice_windows.append([time.monotonic(), None])

    def is_speaking(self) -> bool:
        if self._speaking is not None and self._speaking.poll() is None:
            return True
        if self._speaking is not None:
            self._chime_owed = True     # a reply has just finished playing: say "ready" again
            for window in self._voice_windows:
                if window[1] is None:
                    window[1] = time.monotonic()
        self._speaking = None
        return False

    def heard_itself(self, recorded_at: float) -> bool:
        """Whether sound recorded at `recorded_at` (time.monotonic) came
        while a voice was playing, or in the echo just after. The loop asks
        this of every frame by when it was RECORDED, not when it is read:
        while the Mac is busy (transcribing, or making the Keeper's voice)
        frames queue up, and a frame of the Keeper's voice read after it
        has stopped would otherwise be taken for her."""
        self.is_speaking()          # closes the window of a voice that has just ended
        for started, ended in self._voice_windows:
            if recorded_at >= started - 0.05 and (ended is None or recorded_at <= ended + self.ECHO_TAIL):
                return True
        return False

    # --- the sounds ----------------------------------------------------------

    LISTENING_CHIME_GAP = 10.0      # seconds; the listening chime never plays closer together than this

    def cues_allowed(self) -> bool:
        """Sounds play unless --no-sounds, --no-speak, or the page's
        Read-aloud switch is off."""
        return bool(getattr(self.args, "sounds", True)) and self.aloud()

    def _cue(self, name: str):
        """Play a cue and remember until when a chime is sounding. The blip
        is left out: it plays while she is already talking."""
        seconds = self.cues.play(name)
        if seconds and name != "blip":
            self._cue_until = max(self._cue_until, time.monotonic() + seconds + 0.2)
        return seconds

    def cue_playing(self, now: float) -> bool:
        """Whether one of the ear's chimes is sounding. The microphone hears
        the speakers, so while one plays the loop doesn't let a NEW
        utterance begin (the chime would open one and blip at itself); an
        utterance already open carries on, so she is never cut off."""
        return now < self._cue_until

    def _on_state(self, state: str):
        """Every change of the light: the page hears of it, and some changes
        have a sound. The blip when it starts hearing her (from listening
        or an open entry, so once an utterance); the thinking chime once
        per wait for the Keeper; a done sound for sent and for saved; the
        notice tap when the server can't be reached."""
        previous, self._previous_state = self._previous_state, state
        self._show_state(state)
        if state == "hearing":
            self._chime_owed = False         # she is talking: she knows it works
            if previous in ("listening", "drafting") or previous in (m.light for m in modes.MODES):
                self._cue("blip")
        elif state == "thinking":
            if not self._thinking_chimed:
                self._thinking_chimed = True
                self._cue("thinking")
        elif state in ("sent", "saved", "offline"):
            self._thinking_chimed = False
            self._cue("notice" if state == "offline" else state)

    def note_paused(self, paused: bool):
        """The loop says, every frame, whether the ear is paused; coming
        back from a pause owes the listening chime."""
        if self._was_paused and not paused:
            self._chime_owed = True
        self._was_paused = paused

    def maybe_chime(self, now: float):
        """The listening chime: "the ear is working and ready". Owed at
        startup, after a pause ends and after a reply finishes playing, and
        played the next time the light is on listening with nothing
        playing — never twice within LISTENING_CHIME_GAP (a second one that
        soon is dropped, not delayed). A silent save or the pause between
        utterances owes nothing, so they never chime."""
        if self.is_speaking():           # asked first: a reply ending is what owes the chime
            return
        if not self._chime_owed or self.light.state != "listening":
            return
        self._chime_owed = False
        if self._last_chime is not None and now - self._last_chime < self.LISTENING_CHIME_GAP:
            return
        if self._cue("listening"):
            self._last_chime = now

    # --- sessions waiting on her ------------------------------------------
    # The server keeps the list; a thread here asks for it every
    # NOTICE_POLL_SECONDS (poll_notices) and leaves it for the loop, which
    # shows it, chimes about what she hasn't heard and reads it out
    # (mind_notices). ear_notices.py has the rules in plain words.

    NOTICE_POLL_SECONDS = 30.0

    def poll_notices(self, sleep=time.sleep):
        """Ask the server what is waiting on her, forever (a daemon thread
        started in listen). A failed ask leaves the last list standing."""
        said_offline = False
        while True:
            found = self.sender.notices() if self.sender else None
            if found is not None:
                self._fresh_sessions = found["sessions"]
                self._fresh_notices = found["notices"]
                said_offline = False
            elif not said_offline:
                print("notices: the server didn't answer; keeping the last list", flush=True)
                said_offline = True
            sleep(self.NOTICE_POLL_SECONDS)

    def _quiet_for_notices(self, now: float) -> bool:
        """Nothing is going on that a chime or a read-out would cut into:
        she isn't talking, no entry is open, nothing is awaited or playing."""
        idle_lights = {"listening"} | {m.light for m in modes.MODES}
        return (self.light.state in idle_lights and not self.draft.pending and not self._mode_open
                and not self.awaiting and not self.is_speaking() and not self.cue_playing(now))

    def notices_sound(self) -> bool:
        """Whether notices may make a sound now: only during Spark's hour
        (the ear is in Spark's mode), and not with the page's Silence switch
        on. The rest of the time a new one only pops the window, silently
        (popup.py)."""
        return (self.mode is not None and self.mode.kind == "spark"
                and not self.notices_quiet_flag.exists())

    def mind_notices(self, now: float):
        """Every frame (the loop calls it after maybe_chime): take up a
        fresh list, then — only during Spark's hour, and only for Coding
        notices (notices_sound, ear_notices.sounds_for) — chime about what
        she hasn't heard, at most every ear_notices.CHIME_EVERY seconds, or,
        once a chime has gone unanswered and she has spoken since, read them
        out as the ear goes quiet again. Neither plays while anything else
        is going on, and the chime keeps to the Read-aloud switch
        (cues_allowed)."""
        fresh, self._fresh_notices = self._fresh_notices, None
        dots, self._fresh_sessions = self._fresh_sessions, None
        if dots is not None and self.window is not None:
            self.window.set_sessions(dots)
        sounding = self.notices_sound()
        if sounding != self._notices_sounding:      # Spark's hour began or ended, or Silence was pressed
            self._notices_sounding = sounding
            self._show_notices()
        if fresh is not None:
            arrived = self.bell.update(fresh)
            if arrived:
                print(f"[{_clock()}] notices: {len(arrived)} new — "
                      + "; ".join(f"{n.get('title')} ({n.get('kind')})" for n in arrived), flush=True)
            self._show_notices()
        if self.light.state == "hearing":
            self.bell.she_spoke()
            return
        if not self.notices_sound() or not self._quiet_for_notices(now):
            return
        only = ear_notices.sounds_for
        if self.bell.read_due(only):
            self.read_notices(only=only)
        elif self.bell.chime_due(now, only) and self.cues_allowed():
            self._cue("waiting")
            self.bell.chimed(now)

    def read_notices(self, asked: bool = False, only=None):
        """Read out who is waiting on her, in Spark's voice, and mark what
        was read heard. `asked`: she asked in so many words, so everything
        is read, and an empty list is said too ("Nothing is waiting");
        unasked, only what she hasn't heard that `only` passes."""
        waiting = self.bell.current if asked else self.bell.unheard(only)
        if not waiting and not asked:
            return
        self.bell.mark_heard(None if asked else [n.get("key") for n in waiting])
        self._show_notices()
        print(f"[{_clock()}] notices: reading {len(waiting)}", flush=True)
        # Off the loop, like a reply (await_reply's thread): making the voice
        # takes a moment, and the loop must keep listening meanwhile.
        threading.Thread(target=self.speak, args=(ear_notices.words(waiting),),
                         kwargs={"speaker": "spark"}, daemon=True).start()

    def open_notice(self, payload: dict):
        """She clicked a notice on the page: open its session in her
        browser (the chat beside its terrain) and count it heard."""
        url = str(payload.get("url") or "")
        if not url.startswith("/") or not self.args.url:
            return
        key = payload.get("key")
        if key:
            self.bell.mark_heard([key])
            self._show_notices()
        self.open_on_screen(url, why="notices")

    def open_on_screen(self, url: str, why: str = "show") -> bool:
        """Open one page of her own server where she can see it, in this order:
        the Exocortex app if it is running (its door, desktop.py), else the app
        started with the page left for it, else her browser in a new window.
        Only a path on that server (starting with "/") is ever opened, so
        nothing she said or a server sent can send her somewhere else.
        Returns whether it was opened."""
        if not str(url or "").startswith("/") or not self.args.url:
            return False
        # The app running: its door takes the page and comes forward.
        port = getattr(self.args, "app_port", desktop.PORT)
        if desktop.knock("open", url, port, timeout=2.0):
            print(f"[{_clock()}] {why}: opened {url} in the Exocortex app", flush=True)
            return True
        # The app installed but not running: leave it the page, and start it.
        app = _installed_desktop_app()
        if app is not None:
            try:
                desktop.write_pending(url)
                subprocess.Popen(["open", "-a", str(app)])
                print(f"[{_clock()}] {why}: starting the Exocortex app at {url}", flush=True)
                return True
            except Exception as exc:
                print(f"{why}: couldn't start the Exocortex app ({exc}); opening in the browser", flush=True)
        else:
            print(f"{why}: the Exocortex app isn't installed; opening in the browser", flush=True)
        # Otherwise her browser, as before the app existed.
        address = self.args.url.rstrip("/") + url
        print(f"[{_clock()}] {why}: opening {address}", flush=True)
        try:
            webbrowser.open_new(address)
        except Exception as exc:
            print(f"{why}: couldn't open the browser ({exc})", flush=True)
            return False
        return True

    def show_on_screen(self, text: str):
        """She asked to see something ("pull up all my coding sessions"):
        ask the server which page (ear_show.py), open it, and say what it
        is. Never journaled, in any mode. Asked off the loop, like a reply
        (await_reply's thread): the server may ask a small model, which
        takes seconds, and the loop must keep listening meanwhile."""
        print(f"[{_clock()}] show asked: {text}", flush=True)
        self._show_live("")
        self.show_thread = threading.Thread(target=self._show_now, args=(text,), daemon=True)
        self.show_thread.start()

    def _show_now(self, text: str):
        if not self.sender:
            return self.speak("I can't reach the exocortex to find that.", warning=True)
        answer = self.sender.show(text)
        if answer is None:
            return self.speak("I can't reach the exocortex to find that.", warning=True)
        self.open_on_screen(answer["url"])
        self.speak(answer.get("say") or "Here it is.", cue="sent")

    def _show_notices(self):
        if self.window is not None:
            self.window.set_notices(self.bell.marked(), sounding=self.notices_sound(),
                                    quiet=self.notices_quiet_flag.exists())

    def idle_state(self) -> str:
        # What the light shows between utterances. The loop sets this on every
        # frame, so a wait for the Keeper has to be answered here: set once
        # from the waiting thread, "thinking" was painted over a frame later
        # and a reply on its way looked like nothing happening. An open draft
        # still wins, because she is mid-entry and that is what she is doing.
        # In a mode (talking to the house, or Spark), the mode's own colour, except
        # while its reply is being thought of.
        if self.mode is not None:
            return "thinking" if self.awaiting else self.mode.light
        if self.draft.pending:
            return "drafting"
        return "thinking" if self.awaiting else "listening"

    def tick(self, now: float):
        """Every frame: has silence closed the entry, and is a mode's
        conversation over?"""
        closed = self.draft.tick(now)
        if closed:
            self.send_entry(closed)
        if self.mode is not None:
            self.tick_mode(now)
        self.maybe_breathe(now)

    BREATH_FIRST = 3.0        # seconds into a wait before the first breath (the thinking chime comes first)
    BREATH_EVERY = 7.0        # seconds from one breath to the next

    def maybe_breathe(self, now: float):
        """While a reply is on its way, a soft in-and-out sound every few
        seconds, so she can hear something is thinking (sounds.SWELLS
        "breath"). Not while she talks or a reply is playing, and it stops
        the moment nothing is awaited. Unlike the other cues it doesn't make
        the ear deaf for its length: it is far quieter than speech, and she
        may be talking over the wait on purpose."""
        if not self.awaiting:
            self._breath_at = None
            return
        if self._breath_at is None:
            self._breath_at = now + self.BREATH_FIRST
            return
        if now < self._breath_at:
            return
        self._breath_at = now + self.BREATH_EVERY
        if self.is_speaking() or self.light.state in ("hearing", "heard"):
            return
        self.cues.play("breath")

    # --- a mode: talking to the house ------------------------------------
    # modes.py has the table and the rules in plain words. Everything she
    # says while a mode is on goes into mode_draft, a second Draft, so a
    # journal entry she had open waits untouched underneath.

    def _new_mode_draft(self):
        return drafting.Draft(timeout_seconds=self.args.draft_timeout,
                              close_phrases=tuple(self.args.close_phrase) or drafting.DEFAULT_CLOSE_PHRASES)

    def listening_for_mode(self) -> bool:
        """Whether what she says now is for the mode: while an entry for it
        is open (woken, not yet sent), and in the follow-up listening after
        its reply has played. Between "send it" and the end of the reply it
        is a journal thought, except in a mode that `stays` (Spark), whose
        whole window is its own."""
        if self.mode is None:
            return False
        return self.mode.stays or self._mode_open or self.follow_up_until is not None

    def active_draft(self):
        """The draft the page shows and edits: the mode's while she is
        talking to it."""
        return self.mode_draft if self.listening_for_mode() else self.draft

    def enter_mode(self, mode, now: float):
        """She said a mode's wake phrase. Switching into it plays the mode's
        own cue (sounds.py: "house", "spark"); saying it again while already in it just opens a new entry."""
        if self.mode is not mode:
            self.mode = mode
            print(f"[{_clock()}] {mode.label.lower()}: talking to the {mode.label.lower()}; "
                  f"not the journal until it ends", flush=True)
            self._cue(mode.kind)
        self._mode_open = True
        self._mode_last = now
        self.follow_up_until = None
        self._show_mode()

    def feed_mode(self, text: str, now: float):
        """Her words, for the mode she is talking to: they gather until a
        close phrase sends them."""
        # Talking over a reply that is still coming (Spark's quiet_send):
        # this entry will go by itself once she has been quiet that long.
        if self.mode.quiet_send and text and (self.awaiting or self._held) and not self.mode_draft.pending:
            self._quiet_send = True
        self._mode_open = True
        self._mode_last = now
        self.follow_up_until = None
        closed = self.mode_draft.feed(text, now) if text else None
        self._show_draft(live="")
        self._show_mode()
        if closed is None:
            if text:
                print(f"[{_clock()}] {self.mode.label.lower()} + {text}", flush=True)
            return
        if not closed.text:
            print(f"[{_clock()}] (send it — but nothing was said to the {self.mode.label.lower()})", flush=True)
            self._mode_open = False
            self._follow_up_owed = True
            self.speak("Nothing to send.", cue="notice")
            return
        self.send_mode_entry(closed)

    def tick_mode(self, now: float):
        """Every frame while a mode is on: three ways the conversation ends.
        An entry left in silence past the draft timeout is not sent by House
        (lights shouldn't change unasked): it is kept in the local log, the
        notice sound plays, and the ear goes back to journaling. Spark's
        (`send_on_silence`) is sent, marked as closed by silence. A reply
        that has finished playing starts the follow-up listening; the
        follow-up running out with nothing said ends it."""
        mode = self.mode
        closed = self.mode_draft.tick(now)
        if closed is not None and mode.send_on_silence:
            print(f"[{_clock()}] {mode.label.lower()}: quiet for {int(self.mode_draft.timeout_seconds)}s; "
                  f"sent as it is", flush=True)
            return self.send_mode_entry(closed)
        if closed is not None:
            print(f"[{_clock()}] {mode.label.lower()}: quiet for {int(self.mode_draft.timeout_seconds)}s; "
                  f"not sent: {closed.text}", flush=True)
            heard = wake.Heard(kind=mode.kind, text=closed.text)
            entry = self._log_entry(heard, closed_by="silence")
            entry["dropped"] = True
            shown = self._show_entry(heard, closed_by="silence")
            self._show_change(shown, status="dropped")
            self._write_log(entry)
            self._cue("notice")
            return self.leave_mode("an entry left in silence is not sent")
        if mode.quiet_send:
            self._after_quiet(mode, now)
        if self._leave_owed and not self.is_speaking() and not self._held:
            return self.leave_mode(f"{mode.name or mode.label} heard she wanted the journal back")
        if self._mode_open and not self.mode_draft.pending and now - self._mode_last >= self.mode_draft.timeout_seconds:
            if not mode.stays:
                return self.leave_mode("woken, then nothing said")
            # Woken and nothing said yet: a mode that stays just listens out
            # its window, counted from when she woke it.
            self._mode_open = False
            self.follow_up_until = self._mode_last + mode.follow_up
            self._show_mode()
        if self._follow_up_owed and not self.awaiting and not self.is_speaking() and not self._held:
            self._follow_up_owed = False
            self.follow_up_until = now + mode.follow_up
            print(f"[{_clock()}] {mode.label.lower()}: listening for {mode.name or mode.label} "
                  f"for {int(mode.follow_up)}s", flush=True)
            self._show_mode()
        if (self.follow_up_until is not None and now >= self.follow_up_until and not self._mode_open
                and not self.awaiting):
            self.leave_mode(f"quiet for {int(mode.follow_up)}s")

    def _talking(self) -> bool:
        """Whether she is mid-sentence right now (heard, not yet written)."""
        return getattr(self.light, "state", None) in ("hearing", "heard")

    def _after_quiet(self, mode, now: float):
        """Once she has been quiet `quiet_send` seconds: a reply held while
        she talked is read out (one at a time, in order), and what she said
        over it goes, as if she'd said "send it". The reading starts first,
        so the answer to her new words, however fast, waits behind it."""
        if self._talking() or now - self._mode_last < mode.quiet_send:
            return
        if self._held and not self.is_speaking():
            text, shown, speaker = self._held[0]
            print(f"[{_clock()}] {mode.label.lower()}: she's quiet; reading the reply that waited", flush=True)
            self.speak(text, shown=shown, speaker=speaker)
            self._held.pop(0)
        if self._quiet_send and self._mode_open and self.mode_draft.pending:
            self._quiet_send = False
            print(f"[{_clock()}] {mode.label.lower()}: quiet for {int(mode.quiet_send)}s after "
                  f"talking over the reply; sending what she said", flush=True)
            closed = self.mode_draft.close_now(now)
            if closed is not None:
                self.send_mode_entry(closed)

    def leave_mode(self, why: str):
        """Back to journaling. Whatever was still in the mode's draft is let
        go (it was either sent or kept in the log already). The listening
        chime says "journaling again"."""
        mode, self.mode = self.mode, None
        self.mode_draft = self._new_mode_draft()
        self._mode_open = False
        self.follow_up_until = None
        self._follow_up_owed = False
        self._leave_owed = False
        self._held = []                 # its words are on the page already; going back to the journal drops the voice
        self._quiet_send = False
        self._chime_owed = True
        print(f"[{_clock()}] back to journaling ({why})", flush=True)
        self._show_mode()
        self._show_draft()

    def send_mode_entry(self, closed: drafting.Closed):
        """A finished entry for the mode, closed by "send it" (or, for a mode
        that sends on silence, by a minute of quiet): sent at once (never
        spooled), and its reply awaited and spoken in the mode's own voice
        — shown only, when silence closed it, the way a quiet journal entry
        gets no voice. Kept in the local log; never in the journal."""
        mode = self.mode
        closed_by = closed.closed_by
        heard = wake.Heard(kind=mode.kind, text=closed.text)
        print(f"[{_clock()}] to {mode.name or mode.label}: {closed.text}", flush=True)
        entry = self._log_entry(heard, closed_by=closed_by)
        if closed.spoken is not None and closed.spoken != closed.text:
            entry["spoken"] = closed.spoken
        self._mode_open = False
        self._follow_up_owed = True
        self._show_draft()
        self._show_mode()
        shown = self._show_entry(heard, closed_by=closed_by)
        if not self.sender:
            self.light.set("sent")
            self.speak("Got it.", shown=shown)
            self._write_log(entry)
            return
        self.light.set("thinking")
        payload = build_payload(heard, datetime.now(), self.args.device_name, self.args.secret, closed_by=closed_by)
        reply = self.sender.send(payload, timeout=self.REPLY_TIMEOUT, keep=False)
        entry["sent"] = bool(reply and reply.get("ok"))
        if reply is None:
            self._show_change(shown, status="unsent")
            self.light.set("offline")
            name = mode.name or mode.label
            self.speak(f"{name[0].upper() + name[1:]} couldn't be reached. Nothing was sent.", shown=shown, cue="notice")
        elif not reply.get("ok"):
            self._show_change(shown, status="refused")
            self.light.set("offline")
        elif reply.get("pending"):
            self._show_change(shown, status="sent", awaiting=True)
            threading.Thread(target=self.await_reply, args=(reply["pending"],),
                             kwargs={"shown": shown, "speaker": mode.speaker,
                                     "quietly": closed_by == "silence"}, daemon=True).start()
        else:
            # The server answered itself ("The house is busy…"): the ear's
            # own news, shown with the notice tap.
            self.light.set("sent")
            self._show_change(shown, status="sent", reply=reply.get("reply") or "")
            self.speak(reply.get("reply") or "Done.", shown=shown, cue="notice")
        self._write_log(entry)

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
        self.handle_utterance(text, now, samples=segment.samples)

    def hear_live(self, cutter, now: float):
        """Every frame while she talks: let the live words take a look."""
        if self.live and cutter.listening:
            self.live.offer(cutter.peek, now)

    LEVEL_EVERY = 0.1      # seconds between level sends: about ten a second

    def hear_level(self, frame, cutter, now: float):
        """Every frame: while she talks, note the frame's loudness, and
        about ten times a second send what has gathered to the page (the
        background wave). When she stops, one last 0 lets the wave settle.
        Nothing is sent between utterances."""
        if not self.window:
            return
        if cutter.listening:
            self._levels.append(level_of(seg.frame_rms(frame), cutter.threshold))
            self._level_open = True
        elif self._level_open:
            self._levels.append(0.0)
            self._level_open = False
        else:
            return
        if self._levels and (now - self._level_sent >= self.LEVEL_EVERY or not self._level_open):
            self.window.set_level(self._levels)
            self._levels = []
            self._level_sent = now

    def drop_live(self):
        """An utterance was thrown away (paused mid-word): clear its live words."""
        if self.live:
            self.live.finish()
        self._show_live("")

    def handle_utterance(self, text: str, now: float, samples=None):
        # "Any notices?" in any mode, the whole utterance only: read who is
        # waiting on her (ear_notices.ASKS), and nothing goes to the journal.
        if ear_notices.asks_for_notices(text):
            print(f"[{_clock()}] notices asked: {text}", flush=True)
            self._show_live("")
            return self.read_notices(asked=True)
        heard = wake.parse(text)
        # "Pull up my coding sessions" in any mode, the whole utterance only
        # (show.py): open that page on her screen, and nothing goes to the
        # journal or to a mode. After "hey exo" it counts too.
        asked = heard.text if heard.kind == "command" else text
        if show.asks_to_show(asked):
            return self.show_on_screen(asked)
        # A mode's wake phrase ("hi house") switches to it; while a mode is
        # on, everything but a "hey exo" command is for it, and its exit
        # phrase ("thanks house") ends it.
        mode = modes.by_kind(heard.kind)
        if mode is not None:
            self.enter_mode(mode, now)
            self.feed_mode(heard.text, now)
            return
        if self.mode is not None and heard.kind != "command":
            if modes.is_exit(self.mode, text):
                print(f"[{_clock()}] {self.mode.label.lower()}: {text}", flush=True)
                self._show_live("")
                return self.leave_mode("she said goodbye")
            if self.listening_for_mode():
                return self.feed_mode(text, now)
            # Sent, and the reply not yet played out: this one is for the journal.
        if heard.kind == "command":
            print(f"[{_clock()}] command: {heard.text}", flush=True)
            self._show_live("")
            self.send_command(heard)
            return
        # Keep this utterance's sound with the entry it is joining. Below the
        # command check on purpose: "hey exo…" is not part of an entry, so its
        # sound must not be left behind to be filed with whatever she says next.
        if samples is not None:
            self._entry_audio.append(samples)
        closed = self.draft.feed(text, now)
        self._show_draft(live="")       # the final words replace the live ones, in one picture
        if closed is None:
            print(f"[{_clock()}] + {text}", flush=True)
            return
        if not closed.text:
            print(f"[{_clock()}] (send it — but nothing is drafted)", flush=True)
            self.speak("Nothing to send.", cue="notice")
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
                self.speak(reply["reply"], shown=shown)     # the ear bot's answer: the sent sound has played
        else:
            self.speak("Got it.", shown=shown, cue="sent")
        self._write_log(entry)

    def send_entry(self, closed: drafting.Closed):
        """A finished entry. Closed by command: wait for words and speak
        them. Closed by silence: save it and show the saved colour only."""
        heard = wake.Heard(kind="note", text=closed.text)
        print(f"[{_clock()}] entry ({closed.closed_by}): {closed.text}", flush=True)
        entry = self._log_entry(heard, closed_by=closed.closed_by)
        self._keep_entry_sound(entry)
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
                # The server answered at once instead of asking the Keeper
                # ("Saved. The Keeper is busy…"): that is news, so the notice tap.
                self.speak(reply.get("reply") or "Saved.", shown=shown, cue="notice" if reply.get("reply") else None)
            else:
                self.light.set("saved")
        else:
            self.light.set("sent" if closed.closed_by == "command" else "saved")
            if closed.closed_by == "command":
                self.speak("Got it.", shown=shown)
        self._write_log(entry)

    def await_reply(self, pending: dict, sleep=time.sleep, clock=time.monotonic, shown=None,
                    speaker: str = "keeper", quietly: bool = False):
        """Poll the reply door until the Keeper (or a mode's fairy, named by
        its speaker: "house", "spark") has answered, then speak it in that
        voice — or only show it, `quietly`, for an entry silence closed.
        Gives up out loud after KEEPER_WAIT (a mode's own `wait`) so the loop
        always closes; a Keeper reply still lands in the journal when it
        comes. A reply marked `leave` (the fairy understood she wants to go
        back to journaling) ends the mode once it has played. While this
        runs the entry is counted in `awaiting`, which is what keeps the
        light on "thinking" (see idle_state)."""
        mode = next((m for m in modes.MODES if m.speaker == speaker), None)
        who = "The Keeper"
        if mode is not None:
            name = mode.name or mode.label
            who = name[0].upper() + name[1:]
        self.awaiting += 1
        self.light.set("thinking")
        print(f"[{_clock()}] {who.lower()} has it", flush=True)
        if self.aloud() and not quietly:
            self.voice.warm()
        try:
            deadline = clock() + (mode.wait if mode is not None else self.KEEPER_WAIT)
            steps_shown = None
            while clock() < deadline:
                sleep(self.POLL_SECONDS)
                answer = self.sender.poll_reply(pending, self.args.device_name)
                if answer is None:
                    continue                 # unreachable for a moment; keep asking
                # What it is doing meanwhile, for the rolling line on the
                # page (routes/ear.py working_steps); sent only when it changes.
                if not answer.get("done") and answer.get("steps") is not None and answer["steps"] != steps_shown:
                    steps_shown = answer["steps"]
                    self._show_change(shown, steps=steps_shown)
                if answer.get("done"):
                    # Spark put something on her screen ([[show: …]], routes/ear.py).
                    if isinstance(answer.get("show"), dict):
                        self.open_on_screen(answer["show"].get("url"), why="spark show")
                    reply = answer.get("reply") or ("Done." if mode is not None else "Saved.")
                    print(f"[{_clock()}] {speaker}: {reply}", flush=True)
                    self._show_change(shown, awaiting=False, reply=answer.get("reply") or "", steps=[])
                    self._log_change(pending.get("card"), reply=answer.get("reply") or "")
                    if answer.get("leave") and mode is not None and self.mode is mode:
                        print(f"[{_clock()}] {mode.label.lower()}: she wants the journal back; "
                              f"going back once this has played", flush=True)
                        self._leave_owed = True
                    self.light.set("sent")
                    # She is talking over it (a mode with quiet_send), or
                    # an earlier reply is still waiting its turn: the words
                    # are on the page now, the voice waits, in order.
                    if (answer.get("reply") and not quietly and mode is not None and mode.quiet_send
                            and self.mode is mode
                            and (self._talking() or self.mode_draft.pending or self._held
                                 or self.is_speaking())):
                        print(f"[{_clock()}] {speaker}: she's talking; the reply waits until she's quiet", flush=True)
                        self._held.append((reply, shown, speaker))
                    elif answer.get("reply") and quietly:
                        rate = getattr(self.args, "speech_rate", DEFAULT_SPEECH_RATE)
                        self._show_speaking(shown, reply, rate, False, speaker=speaker)
                    elif answer.get("reply"):
                        self.speak(reply, shown=shown, speaker=speaker)
                    else:
                        self.speak(reply, shown=shown, cue="notice")     # the turn ended with no words
                    return
            self._show_change(shown, awaiting=False, late=True)
            self.light.set("sent")
            if mode is not None and mode.stays:
                self.speak(f"{who} is still on it. The answer will be in its chat.", shown=shown, cue="notice")
            elif mode is not None:
                self.speak(f"{who} didn't answer in time.", shown=shown, cue="notice")
            else:
                self.speak("The Keeper is still thinking. The answer will be in the journal.", shown=shown, cue="notice")
        finally:
            self.awaiting -= 1

    def aloud(self) -> bool:
        """Whether replies are read out loud: not with --no-speak, and not
        while the page's switch is off (the `quiet` file exists)."""
        return bool(self.args.speak) and not self.quiet_flag.exists()

    def speak(self, text: str, shown=None, warning: bool = False, speaker: str = "ear", cue: str | None = None):
        """Say something. Only the Keeper has a voice: the ear's own lines
        ("Got it.", "Nothing to send.", "Saved. The Keeper is busy…") are
        shown on the page as words, with `cue` (a sound, see Cues) instead
        of being read out, so the ear never makes her deaf for them. `shown`
        is the entry it answers in the window's list. A warning (the
        microphone isn't allowed) is the error sound, played even with the
        Read-aloud switch off, and words that stay on the page.

        `speaker="keeper"` is the Keeper's reply, `speaker="house"` House's,
        `speaker="spark"` Spark's:
        played in its own voice while that is still being made, else in a Mac
        voice, and put on the page with the pace and loudness shape of that
        very sound, timed from when it starts playing (_speak_voice)."""
        rate = getattr(self.args, "speech_rate", DEFAULT_SPEECH_RATE)
        if warning:
            # An error the ear can't fix itself: the error sound (even with
            # the Read-aloud switch off; only --no-speak or --no-sounds stop
            # it) and the words on the page, kept there until something
            # else is said. No voice: the ear has none.
            print(f"[{_clock()}] ear error: {text}", flush=True)
            if self.args.speak and getattr(self.args, "sounds", True):
                _play_file(sounds.make_cue("error", self.cues.folder))
            self._show_speaking(shown, text, rate, False, speaker="ear", warning=True)
            return
        if speaker == "keeper" or speaker in (m.speaker for m in modes.MODES):
            return self._speak_voice(text, shown, rate, speaker)
        print(f"[{_clock()}] ear: {text}", flush=True)
        if cue:
            self._cue(cue)
        self._show_speaking(shown, text, rate, False, speaker="ear")

    def _speak_voice(self, text: str, shown, rate: int, speaker: str = "keeper"):
        # Say the Keeper's (or House's) words, in the best voice there is:
        # its designed voice, else a Mac voice — the house its own, so the
        # two never sound alike. The ear keeps listening until sound actually
        # plays, and is deaf only from then (self.speaking is the program
        # playing it).
        if not self.aloud():
            self._show_speaking(shown, text, rate, False, speaker=speaker)
            return
        # Put the words up at once; the page lights them as they are spoken.
        self._show_speaking(shown, text, rate, True, speaker=speaker, preparing=True)
        if self.voice.server_url and self._speak_streamed(text, shown, rate, speaker):
            return
        mac_voice = {"house": self.house_mac_voice, "spark": self.spark_mac_voice}.get(speaker, self.voice.mac_voice)
        if not self.voice.server_url:
            print(f"  {speaker} voice: no designed voice running; using the Mac voice "
                  f"({mac_voice or 'the default one'})", flush=True)
        rendering = self.voice.mac(text, mac_voice)
        if rendering is None and mac_voice and speaker != "keeper":
            print(f"  {speaker} voice: the Mac voice {mac_voice!r} didn't work; using the default one", flush=True)
            rendering = self.voice.mac(text, None)
        playing = _play_file(rendering["path"]) if rendering else None
        if playing is None:
            # Nothing to play from a file: the Mac voice straight out, at the
            # usual pace, as the ear always could.
            print(f"  {speaker} voice: no sound file to play; speaking with `say` directly", flush=True)
            self.speaking = _say(text, mac_voice, rate)
            self._show_speaking(shown, text, rate, self.speaking is not None, speaker=speaker)
            return
        self.speaking = playing
        try:
            levels = sounds.envelope(rendering["path"], per_second=LEVELS_PER_SECOND)
        except Exception as exc:
            print(f"  keeper voice: couldn't read the sound's shape ({exc})", flush=True)
            levels = []
        self._show_speaking(shown, text, words_per_minute(text, rendering["seconds"]), True,
                            speaker=speaker, levels=levels, voice=rendering["how"])

    def _speak_streamed(self, text: str, shown, rate: int, speaker: str = "keeper") -> bool:
        """Say the reply in the designed voice (`speaker`'s) while it is
        still being made. False when no sound came at all, and the caller
        uses the Mac voice."""
        asked = time.monotonic()
        try:
            samples_a_second, pieces = self.voice.open_stream(text, voice=speaker)
        except Exception as exc:
            print(f"  {speaker} voice: {self.voice.why(exc)}; using the Mac voice instead", flush=True)
            return False
        player = _play_stream(samples_a_second)
        hold_back = reply_stream.HoldBack(text)
        sound, sent, levels, started_at = bytearray(), 0, [], None

        def feed():
            """Give the player what it hasn't had yet, and tell the page. The
            real pace isn't known until the end, so until then the page goes
            at the usual one."""
            nonlocal sent, started_at, player
            try:
                player.stdin.write(sound[sent:])
                player.stdin.flush()
            except OSError as exc:
                print(f"  keeper voice: the player stopped early ({exc})", flush=True)
                player = None
                return
            sent = len(sound)
            if started_at is None:
                started_at = time.time() + 0.1       # the speaker takes a moment to be heard
                self.speaking = player               # deaf from here until the player ends
                print(f"  {speaker} voice: speaking {time.monotonic() - asked:.1f}s after the words came", flush=True)
            self._show_speaking(shown, text, rate, True, speaker=speaker, voice=speaker,
                                levels=sounds.as_shares(levels), started_at=started_at)
        try:
            for piece in pieces:
                sound += piece
                levels += sounds.loudness(struct.unpack(f"<{len(piece) // 2}h", piece),
                                          samples_a_second, LEVELS_PER_SECOND)
                made = len(sound) / 2 / samples_a_second
                if player and (started_at or hold_back.ready(made, time.monotonic())):
                    feed()
        except Exception as exc:
            print(f"  keeper voice: the reply was cut short ({self.voice.why(exc)})", flush=True)
        if not sound:
            if player:
                player.stdin.close()
            return False
        if player and sent < len(sound):
            feed()                                   # a reply too short to need holding back
        if player:
            player.stdin.close()
        seconds = len(sound) / 2 / samples_a_second
        path = self.voice.keep(bytes(sound), samples_a_second)
        if started_at is None:
            # No player to feed: play the whole thing from its file.
            self.speaking = _play_file(path)
            started_at = time.time()
        self._show_speaking(shown, text, words_per_minute(text, seconds), True, speaker=speaker, voice=speaker,
                            levels=sounds.envelope(path, per_second=LEVELS_PER_SECOND), started_at=started_at)
        return True

    def _show_speaking(self, shown, text: str, pace: float, aloud: bool, speaker: str, levels=None, voice=None,
                       warning: bool = False, preparing: bool = False, started_at: float | None = None):
        """Tell the page what is being said, from now, at `pace` words a
        minute. `levels` is the sound's loudness shape (LEVELS_PER_SECOND
        values a second) for the background wave; `voice` says whose voice
        played it ("keeper" for the designed one, "mac" for the Mac's).
        `preparing` means the words are here and the voice isn't yet."""
        if not self.window:
            return
        speaking = {"n": shown, "text": text, "started_at": started_at or time.time(), "words_per_minute": pace,
                    "aloud": aloud, "speaker": speaker}
        if levels:
            speaking.update(levels=levels, levels_per_second=LEVELS_PER_SECOND)
        if voice:
            speaking["voice"] = voice
        if preparing:
            speaking["preparing"] = True
        if warning:
            speaking["warning"] = True      # the page keeps these words up until something else is said
        self.window.set_speaking(speaking)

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
            draft = self.active_draft()     # the house entry while she talks to the house
            saves_at = time.time() + draft.timeout_seconds if draft.pending else None
            self.window.set_draft(draft.text, saves_at, parts=draft.parts, live=live, edit_id=edit_id)
            # Without a running pop-up window (popup.py needs pywebview, and
            # can stop), the next best thing: open the page in the browser
            # when she starts an entry and no page is open on it.
            if draft.pending and not self._popup_alive() and not self.window.watched():
                webbrowser.open(self.window.url)

    def _show_mode(self):
        """Tell the page which conversation the ear is in: None for
        journaling, else {kind, label, open (an entry is gathering),
        listening_until (clock time the after-reply listening ends)}."""
        if not self.window:
            return
        if self.mode is None:
            return self.window.set_mode(None)
        until = None
        if self.follow_up_until is not None:
            until = time.time() + max(0.0, self.follow_up_until - time.monotonic())
        self.window.set_mode({"kind": self.mode.kind, "label": self.mode.label, "open": self._mode_open,
                              "listening_until": until})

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
            # While she talks to the house, the box is the house entry.
            draft = self.active_draft()
            if action in ("edit", "send") and isinstance(payload.get("text"), str):
                draft.edit(payload["text"], self._seen(payload), now)
                if draft is self.mode_draft:
                    self._mode_open, self._mode_last = True, now
                self._show_draft(edit_id=payload.get("id"))
            if action == "send":
                closed = draft.close_now(now)
                if closed and draft is self.mode_draft:
                    self.send_mode_entry(closed)
                elif closed:
                    self.send_entry(closed)
            elif action == "hold":
                draft.touch(now)
                if draft is self.mode_draft:
                    self._mode_last = now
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
            elif action == "open-window":
                self.window.ask_to_open()
            elif action == "open-notice":
                self.open_notice(payload)
            elif action == "notices-quiet-on":
                self.notices_quiet_flag.touch()
                self._show_notices()
            elif action == "notices-quiet-off":
                self.notices_quiet_flag.unlink(missing_ok=True)
                self._show_notices()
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

    def _keep_entry_sound(self, entry: dict):
        """Save the sound of the entry just closed, and note the file on it.
        The held sound is let go either way, so one entry's sound can never
        follow the next one."""
        chunks, self._entry_audio = self._entry_audio, []
        if not getattr(self.args, "keep_audio", True) or not chunks:
            return
        path = save_entry_audio(self.home, chunks, SAMPLE_RATE)
        if path is None:
            return
        entry["audio"] = str(path.relative_to(self.home))
        print(f"  sound kept: {entry['audio']} ({path.stat().st_size // 1024} KB)", flush=True)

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
        # Something said to a mode (House, Spark) is never spooled: it went, or it didn't.
        if logged.get("kind") in (m.kind for m in modes.MODES):
            status = "dropped" if logged.get("dropped") else "sent" if logged.get("sent") else "unsent"
        elif logged.get("refused"):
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
        # Run as the opener app's own program where that was built, so the Dock
        # shows the ear and not "Python"; plain Python otherwise.
        program = mac_window.window_program(_opener_path()) or sys.executable
        ear.popup = subprocess.Popen([program, str(pathlib.Path(__file__).resolve().parent / "popup.py"),
                                      ear.window.url, str(args.big_after)])
        atexit.register(ear.popup.terminate)
        print(f"pop-up: started as process {ear.popup.pid}", flush=True)
        threading.Thread(target=_report_popup_exit, args=(ear.popup,), daemon=True).start()
    else:
        print("  (pywebview isn't installed, so the window opens in the browser; "
              "`./venv/bin/pip install -r requirements.txt` adds the pop-up)", flush=True)


def _report_voice_exit(process):
    """Say so in the log when the voice server stops: like the pop-up, it
    should run as long as the ear does."""
    code = process.wait()
    print(f"keeper voice: the voice server stopped (exit code {code}); replies use the Mac voice now", flush=True)


def start_server_hearing(ear: "Ear", args, wants_live: bool):
    """Hear through the exocortex's /api/ear/hearing door (see start_hearing).

    The timeout is long because the server's own model may still be loading
    the first time it's asked (the Mac's is already warm). The live words
    come once a second, not four times, because when the Mac is asleep the
    server's processor does them, and it is much slower than the Mac's
    graphics chip."""
    ear.transcriber.url = args.url.rstrip("/") + "/api/ear/hearing"
    ear.transcriber.headers = {"X-Ear-Secret": args.secret}
    ear.transcriber.timeout = 60.0
    print("hearing: through the exocortex (the Mac's Parakeet when it is awake, else the server's)"
          + ("" if ear.transcriber.ready() else "; it isn't ready yet, Whisper until it is"), flush=True)
    if wants_live:
        ear.live = LiveWords(LiveHearing(ear.transcriber), ear._show_live, every=1.0, eager=True)
    return None


def start_hearing(ear: "Ear", args, wait_seconds: float = 20.0):
    """Start Parakeet (voice/hear.py) and have the ear hear with it, both for
    the words as she talks and the final ones. Where it can't run — no voice
    venv, `--hearing whisper`, or still not ready after `wait_seconds` — the
    ear hears with Whisper, as it does later on if Parakeet ever stops.

    Where Parakeet can't run here but the ear is connected to the exocortex
    (`--hearing server`, or `parakeet` with no voice venv), the ear hears
    with the exocortex's door instead: it sends each stretch there, and the
    server uses the listening Mac's Parakeet when that Mac is awake and its
    ear is running, otherwise its own. Whisper stays the backup for any
    stretch the server can't answer."""
    python = VOICE_DIR / "venv" / "bin" / "python3"
    wants_live = getattr(args, "live_words", False)
    hearing = getattr(args, "hearing", "parakeet")
    can_reach_server = bool(getattr(args, "url", "") and getattr(args, "secret", "")) and not getattr(args, "dry_run", False)
    if hearing == "server" or (hearing == "parakeet" and not python.exists() and can_reach_server):
        if can_reach_server:
            return start_server_hearing(ear, args, wants_live)
        print("hearing: --hearing server needs --url and --secret; using Whisper", flush=True)
        hearing = "whisper"
    if hearing == "parakeet" and python.exists():
        port = getattr(args, "hearing_port", 8767)
        process = subprocess.Popen([str(python), str(VOICE_DIR / "hear.py"), "--port", str(port)])
        atexit.register(process.terminate)
        ear.transcriber.url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + wait_seconds
        while process.poll() is None and time.monotonic() < deadline and not ear.transcriber.ready():
            time.sleep(0.2)
        if process.poll() is None:
            print(f"hearing: Parakeet, as process {process.pid}"
                  + ("" if ear.transcriber.ready() else " (still loading; Whisper until it is ready)"), flush=True)
            if wants_live:
                ear.live = LiveWords(LiveHearing(ear.transcriber), ear._show_live, every=0.25, eager=True)
            return process
        ear.transcriber.url = None
        print("hearing: Parakeet stopped while starting; using Whisper", flush=True)
    else:
        print("hearing: Whisper (for the faster one: sh voice/setup.sh)", flush=True)
    if wants_live:
        # A second, small model on two threads, so the words on screen keep up
        # without the laptop's fan and battery paying for it.
        ear.live = LiveWords(Transcriber(args.live_model, args.language, cpu_threads=2), ear._show_live)
        print(f"live words: whisper '{args.live_model}', 2 threads", flush=True)
    return None


def start_voice(ear: "Ear", args, home: pathlib.Path):
    """Start the Keeper's voice server (voice/serve.py) beside the ear, in
    the voice's own venv, and point the ear's Voice at it. Only when that
    venv and the designed clip (keeper.wav) both exist; otherwise say which
    step is missing, and replies use the Mac voice. Stopped with the ear the
    same way as the pop-up: on exit here, and by itself if its parent goes."""
    python = VOICE_DIR / "venv" / "bin" / "python3"
    clip = home / "voice" / "keeper.wav"
    house_clip = home / "voice" / "house.wav"
    spark_clip = home / "voice" / "spark.wav"
    if not getattr(args, "neural_voice", True):
        print("keeper voice: off (--no-neural-voice); replies use the Mac voice", flush=True)
        return None
    if not python.exists():
        print("keeper voice: not set up, so replies use the Mac voice (to set it up: sh voice/setup.sh)", flush=True)
        return None
    if not house_clip.exists():
        print("house voice: not designed yet, so House speaks in a Mac voice "
              "(to design it: voice/venv/bin/python3 voice/design.py --voice house)", flush=True)
    if not spark_clip.exists():
        print("spark voice: not designed yet, so Spark speaks in a Mac voice "
              "(to design it: voice/venv/bin/python3 voice/design.py --voice spark)", flush=True)
    if not clip.exists():
        print("keeper voice: not designed yet, so replies use the Mac voice "
              "(to design it: voice/venv/bin/python3 voice/design.py)", flush=True)
        if not house_clip.exists() and not spark_clip.exists():
            return None
    port = getattr(args, "voice_port", 8766)
    process = subprocess.Popen([str(python), str(VOICE_DIR / "serve.py"), "--port", str(port), "--home", str(home)])
    atexit.register(process.terminate)
    print(f"keeper voice: started the voice server as process {process.pid}, on 127.0.0.1:{port}", flush=True)
    threading.Thread(target=_report_voice_exit, args=(process,), daemon=True).start()
    ear.voice.server_url = f"http://127.0.0.1:{port}"
    return process


# ---------------------------------------------------------------------------
# Always running: a macOS launch agent.
# ---------------------------------------------------------------------------

AGENT_LABEL = "org.exocortex.ear"
APP_NAME = "The Ear"
OPENER_NAME = "Open The Ear"      # the little app she presses to bring the window up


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


def opener_info(executable: str) -> dict:
    """The opener app's description of itself. No microphone line: it never
    listens. It keeps its Dock icon (no LSUIElement) — it is meant to be
    clicked, and a thing with no icon can't be put in the Dock or dragged
    into the Finder sidebar, which is the whole point of it."""
    return {
        "CFBundleIdentifier": AGENT_LABEL + ".opener",
        "CFBundleName": OPENER_NAME,
        "CFBundleDisplayName": OPENER_NAME,
        "CFBundleExecutable": executable,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSArchitecturePriority": ["arm64", "x86_64"],
    }


DESKTOP_APP_NAME = "Exocortex"   # the app the ear opens pages in (desktop.py)


def desktop_app_info(executable: str) -> dict:
    """Exocortex.app's description of itself. A bundle id of its own, not the
    ear's: the Mac keeps each app's cookies apart, and this app's are her
    login, which must not be wiped by the pop-up (it runs in private mode).
    A Dock icon (no LSUIElement), its own icon file, and the window runs in
    its main program (mac_window.HOLDS_WINDOW)."""
    return {
        "CFBundleIdentifier": "org.exocortex.app",
        "CFBundleName": DESKTOP_APP_NAME,
        "CFBundleDisplayName": DESKTOP_APP_NAME,
        "CFBundleExecutable": executable,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "CFBundleIconFile": "exocortex.icns",
        "NSHighResolutionCapable": True,
        "LSArchitecturePriority": ["arm64", "x86_64"],
        mac_window.HOLDS_WINDOW: True,
    }


def desktop_launcher(program: str, script: str, url: str, log: str) -> str:
    """What Exocortex.app runs when pressed: its own main program again, this
    time handed desktop.py, so Python runs inside the app and the Dock icon
    says Exocortex. The address is the ear's own (EXO_EAR_URL)."""
    command = " ".join(shlex.quote(part) for part in [program, script, "--url", url])
    return ("#!/bin/sh\nexport PYTHONUNBUFFERED=1\n"
            f"exec {command} >> {shlex.quote(log)} 2>&1\n")


def opener_script(key_file: str, port: int, app_path: str) -> str:
    """What the opener runs: ask the ear that is already running to put its
    window up, and start the ear only if there is none to ask.

    It asks rather than launching because the ear is always running already
    (launchd keeps it so) and a second one would fight the first for the
    microphone and for the page's port. Clicking the ear's own app does
    nothing at all — it has no Dock icon and no window for macOS to bring
    forward — which is why this is a thing of its own."""
    lines = [
        "#!/bin/sh",
        "# Ask the running ear to open its window. --fail makes a refusal count",
        "# as a failure here; nothing is printed when it works.",
        "key=$(cat %s 2>/dev/null)" % shlex.quote(key_file),
        'if [ -n "$key" ] && curl -fs -o /dev/null --max-time 3 \\',
        "     -X POST -H 'Content-Type: application/json' -d '{}' \\",
        '     "http://127.0.0.1:%d/do/open-window?k=$key"; then' % port,
        "    exit 0",
        "fi",
        "# Nothing answered, so there is no ear: start it, and it opens its own way.",
        "open %s" % shlex.quote(app_path),
    ]
    return "\n".join(lines) + "\n"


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


def _opener_path():
    return pathlib.Path("~/Applications").expanduser() / f"{OPENER_NAME}.app"


def _desktop_app_path():
    return pathlib.Path("~/Applications").expanduser() / f"{DESKTOP_APP_NAME}.app"


def _installed_desktop_app():
    """Exocortex.app, when it is installed on this Mac; else None."""
    app = _desktop_app_path()
    return app if sys.platform == "darwin" and app.exists() else None


def install_desktop_app(url: str, home: pathlib.Path) -> str:
    """Build ~/Applications/Exocortex.app, the window the ear opens pages in
    (desktop.py), and try it for real. Returns "" when it works, else what
    went wrong — and then there is no app, so the ear uses the browser."""
    app_path = _desktop_app_path()
    library = mac_window.python_library()
    if not library:
        return "this Python can't be loaded into an app"
    program = app_path / "Contents" / "MacOS" / "exocortex"
    script = desktop_launcher(str(program), str(pathlib.Path(desktop.__file__).resolve()), url,
                              str(desktop.home_dir() / "desktop.log"))
    trouble = build_app(app_path, desktop_app_info("exocortex"), script, "exocortex", home, library,
                        icon_png=str(desktop.ICON))
    trouble = trouble or mac_window.program_works(mac_window.window_program(app_path))
    if trouble:
        shutil.rmtree(app_path, ignore_errors=True)
    return trouble


def build_app(app_path: pathlib.Path, info: dict, script: str, executable: str,
              home: pathlib.Path, library: str = "", icon_png: str = "") -> str:
    """Build one of the two little apps: a folder macOS treats as one thing,
    holding its description, the shell script that does the work, and a
    compiled stand-in as its main program (see stub_source — a script in that
    seat is refused on an Apple-chip Mac). Built fresh each time so old
    settings never linger. Given Python's `library`, the main program can also
    hold the window (mac_window.window_app_source), and the app gets an icon:
    made from `icon_png` when one is given, else the ear's own drawn one.
    Returns "" when it worked, else what went wrong."""
    shutil.rmtree(app_path, ignore_errors=True)
    (app_path / "Contents" / "MacOS").mkdir(parents=True)
    (app_path / "Contents" / "Resources").mkdir(parents=True)
    (app_path / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    launcher = app_path / "Contents" / "Resources" / "launch.sh"
    launcher.touch(mode=0o700)
    launcher.write_text(script)
    launcher.chmod(0o700)
    program = app_path / "Contents" / "MacOS" / executable
    source = home / f"{executable}_stub.c"
    if library:
        source.write_text(mac_window.window_app_source(str(launcher), sys.executable, library))
        icon_file = app_path / "Contents" / "Resources" / info.get("CFBundleIconFile", "ear.icns")
        icon_trouble = mac_window.icon_from_png(pathlib.Path(icon_png), icon_file) if icon_png \
            else mac_window.draw_icon(icon_file)
        if icon_trouble:
            print(f"  (no icon for {app_path.stem}: {icon_trouble})", file=sys.stderr)
    else:
        source.write_text(stub_source(str(launcher)))
    built = subprocess.run(["cc", "-O1", "-o", str(program), str(source)], capture_output=True, text=True) \
        if shutil.which("cc") else None
    source.unlink(missing_ok=True)
    if built is None or built.returncode != 0:
        return built.stderr.strip() if built else "no C compiler found"
    # Sign it "ad hoc" (no certificate, just a seal) where the tool exists:
    # macOS remembers a permission against the seal, so it is asked once
    # and not again after every reinstall of identical contents.
    if shutil.which("codesign"):
        subprocess.run(["codesign", "--force", "--sign", "-", str(app_path)], capture_output=True)
    return ""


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

    # The app, and the opener app beside it. The ear's own app has no Dock
    # icon on purpose (it is a listener); the opener has one, so it can be
    # kept in the Dock or dragged into the Finder sidebar and pressed.
    trouble = build_app(app_path, app_info("ear"), launcher_script(
        sys.executable, str(pathlib.Path(__file__).resolve()), carried_arguments(argv) or list(previous_arguments),
        {"EXO_EAR_URL": args.url, "EXO_EAR_SECRET": args.secret}, str(log)), "ear", home)
    if trouble:
        print("could not build the app's program: this needs Apple's command line tools "
              "(`xcode-select --install`).\n" + trouble, file=sys.stderr)
        return 1
    opener_path = _opener_path()
    opener_says = opener_script(str(home / "window_key"), args.window_port, str(app_path))
    # Built so the window can run inside it, then tried for real. If that
    # doesn't work here it is built again as the plain opener, and the window
    # runs as plain Python with no Dock icon.
    library = mac_window.python_library()
    window_trouble = "this Python can't be loaded into an app"
    if library:
        window_trouble = build_app(opener_path, {**opener_info("open-the-ear"), mac_window.HOLDS_WINDOW: True,
                                                 "CFBundleIconFile": "ear.icns"},
                                   opener_says, "open-the-ear", home, library)
        window_trouble = window_trouble or mac_window.program_works(mac_window.window_program(opener_path))
    opener_trouble = ""
    if window_trouble:
        print(f"  (the window gets no Dock icon of its own: {window_trouble})", file=sys.stderr)
        opener_trouble = build_app(opener_path, opener_info("open-the-ear"), opener_says, "open-the-ear", home)
    if opener_trouble:
        # Not fatal: the ear itself is fine, she just has nothing to press.
        print(f"  (couldn't build \"{OPENER_NAME}\": {opener_trouble})", file=sys.stderr)

    # The Exocortex app, beside them: the window pages the ear pulls up open in.
    # Not fatal either: without it they open in the browser, as before.
    desktop_trouble = install_desktop_app(args.url, home)
    if desktop_trouble:
        print(f"  (no \"{DESKTOP_APP_NAME}\" app, so pulled-up pages open in the browser: {desktop_trouble})",
              file=sys.stderr)
    else:
        print(f"built ~/Applications/{DESKTOP_APP_NAME}.app (pulled-up pages open in it)", flush=True)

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
          f"  to open its window:  \"{OPENER_NAME}\" in ~/Applications — drag it into the Dock,\n"
          f"                      or into a Finder window's sidebar, and press it any time\n"
          + ("" if desktop_trouble else
             f"  the exocortex itself: \"{DESKTOP_APP_NAME}\" in ~/Applications (sign in once)\n") +
          f"  what it is doing:  tail -f {log}\n"
          f"  stop for good:     ./venv/bin/python3 ear.py --uninstall")
    return 0


def uninstall_agent() -> int:
    plist_path, app_path = _agent_paths()
    unload_agent(f"gui/{os.getuid()}")
    stop_running(state_dir())
    plist_path.unlink(missing_ok=True)
    shutil.rmtree(app_path, ignore_errors=True)
    shutil.rmtree(_opener_path(), ignore_errors=True)
    shutil.rmtree(_desktop_app_path(), ignore_errors=True)
    print("The ear is stopped and will not start at login.")
    return 0


def listen(args):
    import sounddevice as sd

    home = state_dir()
    paused_flag = home / "paused"
    (home / "ear.pid").write_text(str(os.getpid()))    # so --install / --uninstall can stop this one
    # Being stopped (launchd, a reinstall) exits through the normal way out,
    # so the atexit steps run and the pop-up is stopped with the ear.
    signal.signal(signal.SIGTERM, lambda _signal, _frame: sys.exit(0))
    ear = Ear(args, home)
    if args.window:
        open_window(ear, args, home)
    start_hearing(ear, args)
    start_voice(ear, args, home)
    if ear.sender:
        threading.Thread(target=ear.poll_notices, daemon=True).start()
        replayed = ear.sender.replay()
        if replayed:
            print(f"replayed {replayed} spooled transcript(s)", flush=True)

    frames: "queue.Queue" = queue.Queue()

    def on_audio(indata, _frames, _time, status):
        if status:
            print(f"  audio: {status}", file=sys.stderr)
        frames.put((time.monotonic(), indata[:, 0].copy()))     # when it was recorded, and the sound

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="float32",
        blocksize=FRAME_SAMPLES, device=args.device, callback=on_audio,
    )
    with stream:
        # Listen to the room for a moment to set the loudness gate, unless
        # the threshold was given by hand.
        threshold = args.threshold
        if threshold is None:
            sample = [frames.get()[1] for _ in range(int(1.5 / FRAME_SECONDS))]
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
            recorded_at, frame = frames.get()
            now = time.monotonic()
            ear.do_actions(now, paused_flag)
            paused = paused_flag.exists()
            ear.note_paused(paused)
            if paused:
                ear.light.set("paused")
                if cutter.flush() is not None:
                    ear.drop_live()
                continue
            # Deaf while talking: the reply would otherwise come straight
            # back in as her next utterance. Judged by when the frame was
            # recorded (heard_itself), with a short echo tail. Whatever she
            # was mid-way through when the voice began is closed and kept.
            if ear.heard_itself(recorded_at):
                segment = cutter.flush()
                if segment is not None:
                    ear.handle_segment(segment, now)
                continue
            ear.tick(now)
            # While a chime plays, the cutter is given silence until she is
            # already talking, so the ear's own sound never starts an utterance.
            segment = cutter.feed(frame * 0 if ear.cue_playing(recorded_at) and not cutter.listening else frame)
            ear.hear_live(cutter, now)
            ear.hear_level(frame, cutter, now)
            ear.light.set("hearing" if cutter.listening else ear.idle_state())
            ear.maybe_chime(now)
            ear.mind_notices(now)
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
                        help="the backup whisper model: tiny, base, small (default), medium")
    parser.add_argument("--hearing", choices=("parakeet", "server", "whisper"), default=os.environ.get("EXO_EAR_HEARING", "parakeet"),
                        help="what turns speech into words: parakeet (default; on this machine with the voice venv, "
                             "else through the exocortex), server (always through the exocortex), or whisper")
    parser.add_argument("--hearing-port", type=int, default=int(os.environ.get("EXO_EAR_HEARING_PORT", 8767)),
                        help="the port Parakeet uses, this machine only (default 8767)")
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
    parser.add_argument("--keeper-voice", default=os.environ.get("EXO_EAR_KEEPER_VOICE"),
                        help="the Mac voice the Keeper falls back to when its own voice can't answer (default: --voice)")
    parser.add_argument("--house-voice", default=os.environ.get("EXO_EAR_HOUSE_VOICE"),
                        help=f"the Mac voice House uses until its own is designed (default {DEFAULT_HOUSE_MAC_VOICE})")
    parser.add_argument("--spark-voice", default=os.environ.get("EXO_EAR_SPARK_VOICE"),
                        help=f"the Mac voice Spark uses until its own is designed (default {DEFAULT_SPARK_MAC_VOICE})")
    parser.add_argument("--no-neural-voice", dest="neural_voice", action="store_false",
                        help="don't use the Keeper's designed voice (voice/); the Mac voice reads its replies")
    parser.add_argument("--voice-port", type=int, default=int(os.environ.get("EXO_EAR_VOICE_PORT", 8766)),
                        help="the port the Keeper's voice server uses, this machine only (default 8766)")
    parser.add_argument("--voice-timeout", type=float, default=float(os.environ.get("EXO_EAR_VOICE_TIMEOUT", 20)),
                        help="seconds to wait for the Keeper's voice before using the Mac voice (default 20)")
    parser.add_argument("--speech-rate", type=int, default=int(os.environ.get("EXO_EAR_SPEECH_RATE", DEFAULT_SPEECH_RATE)),
                        help=f"how fast replies are spoken and played on screen, words a minute (default {DEFAULT_SPEECH_RATE})")
    parser.add_argument("--no-audio", dest="keep_audio", action="store_false",
                        help="don't keep the sound of what you say (it is kept by default, "
                             "under ~/.local/share/exo-ear/audio/<date>/)")
    parser.add_argument("--no-sounds", dest="sounds", action="store_false",
                        help="no chimes or blips (the page's 'Read replies aloud' switch silences them too)")
    parser.add_argument("--no-window", dest="window", action="store_false",
                        help="don't open the live page in the browser")
    parser.add_argument("--window-port", type=int, default=int(os.environ.get("EXO_EAR_WINDOW_PORT", 8765)),
                        help="the port the live page is served on, this machine only (default 8765)")
    parser.add_argument("--big-after", type=float, default=float(os.environ.get("EXO_EAR_BIG_AFTER", 180)),
                        help="seconds away from the keyboard before the pop-up opens as the whole "
                             "screen instead of the little panel (default 180)")
    parser.add_argument("--app-port", type=int, default=int(os.environ.get("EXO_DESKTOP_PORT", desktop.PORT)),
                        help=f"the Exocortex app's door, this machine only (default {desktop.PORT})")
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
