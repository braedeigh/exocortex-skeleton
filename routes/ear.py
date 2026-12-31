"""The ear's door: a listener in the room POSTs what it heard, and each
utterance becomes a journal card in the owner's own voice.

The listener is tools/ear/ear.py, running on a separate machine with a
microphone; it transcribes locally and sends only text. This module touches

  tools/stream/stream.py   record() mints the card (who B = the owner's words) —
                           a row in exo.db, so it's searchable the moment it lands
  public_config.py         /api/ear/heard is listed there so the session gate
                           lets a cookie-less machine in; this route then
                           checks the shared secret itself (same pattern as
                           routes/push.py's hook door)
  ear_hearing.py           the hearing doors' words: the listening Mac's
                           Parakeet when it's awake (mac_hearing.py), else
                           this machine's

The doors:
  POST /api/ear/heard   {secret, text, kind (note|command|house|spark), closed_by, heard_at, device}
                        -> {ok, id, reply} or {ok, id, pending: {conv, offset}}
  GET  /api/ear/setup   (logged in) the url and secret to paste into the
                        listener — so setup is "open this page, copy two lines".

The bodies of the heard, reply and delete doors are plain functions —
receive(), reply(), delete() — so the phone's ear (routes/ear_phone.py),
which is behind the normal login instead of the secret, sends its entries
down exactly the same road.

Every card is tagged `voice` (how it came in) and `via:<device>` (which
machine heard it) — the journal shows those two as a source chip, so a spoken
card reads differently from a typed one. A "hey exo …" command is also tagged
`exo-command`, and gets a spoken reply. Today the reply is only an
acknowledgement: commands are recorded, not acted on — the place for a real
dispatcher is _answer_command below.

An entry (kind note) says how it closed: `closed_by` "command" means the
owner said "send it" and wants to hear something back; "silence" means a
minute went by, so the entry is saved and nothing is said.

Who answers is a routing choice (_route): a journal entry goes to the
Keeper — the pinned Keeper session in the Observatory, the same one the
Keeper chat talks to — as an off-the-record turn (the ear already minted the
B card, so the capture hook must not mint a second). The Keeper's reply
comes back through a third door the listener polls, because a Keeper turn
takes longer than a request should wait:

  POST /api/ear/reply   {secret, conv, offset, card, device}
                        -> {done: false} | {done: true, reply}, with
                        `show: {url, say}` when Spark's reply put a page on
                        her screen ([[show: …]], SHOW_MARKER below)
  POST /api/ear/delete  {secret, card}
                        -> {ok: true, deleted: [...]} — take an entry back out
                        of the journal from the listening page, the Keeper's
                        answer to it along with it
  POST /api/ear/notices {secret}
                        -> {ok, notices: [...], sessions: [...]} — every
                        session waiting on her (notices.py), for the ear's
                        popup, chime and read-out, and the active sessions'
                        dots
  POST /api/ear/show    {secret, text}
                        -> {ok, what, url, say} — "pull up my coding
                        sessions": which page of the app to open on her
                        screen, and a sentence to say (ear_show.py)

and two for a room ear that can't hear for itself (on Linux), with the
secret in an X-Ear-Secret header because the body is sound, not JSON:

  GET  /api/ear/hearing/health  -> {ready, mac_ready, why}
  POST /api/ear/hearing/hear    bare 16-bit sound, 16 kHz -> {text}

When it lands, the reply is kept as a K card answering the entry, and the
listener speaks it.

A third kind, `house`, is the owner talking to her home ("hi house, dim the
lamp … send it"). It goes to the house fairy (claude-commands/house.md), a
session of its own in the Personal room (never pinned: the app treats the one
pinned session as the Keeper's, and opens it as the Keeper tab) whose only hands are
scripts/house.py, and is answered through the same polled reply door. It
is **never journaled**: no B card when it is heard, no K card when House
answers (the session is not a journaling one, and the vault's capture hook
only records sessions armed by /journalstart). It lives only in the house
session's own chat and the listening machine's local log.

A fourth kind, `spark`, is coding mode ("hey Spark …", about an hour): her
words go to Spark (spark_session.py, her build partner, which passes them on
to the sessions that build) through its mailbox, so they're taken whether
Spark is free or busy, and the reply door waits for the reply to that very
message (`mail`). Never journaled either; an entry closed by silence still
goes, and Spark is told so. Either fairy can send the ear back to journaling
by ending its reply with LEAVE_MARKER; the reply door answers `leave: true`.

A "hey exo" command goes to the ear bot instead, which
today only acknowledges; the trigger-word and model router it should become
is in the build log. Owner's words: "I want keeper to be responsible for
journaling. So keeper is who responds in a session when I'm journaling. I
will need commands for other things. Maybe an ear bot or something that
decides where to route messages both with LLM and other trigger words."
"""
from __future__ import annotations

import fcntl
import hmac
import re
import secrets
from datetime import datetime

from flask import request, jsonify

import json

import ear_hearing
import mac_hearing
import store
from tools.stream import stream

HEARING_SOUND_LIMIT = 16000 * 2 * 120   # two minutes; the ear cuts a stretch at 30 s


def _secret_path():
    return store.DATA_DIR / "ear_secret"


def _secret() -> str:
    """The shared secret the listener authenticates with, generated on first
    need. Same lock pattern as routes/push.py: the file is read far more often
    than written, so the common path never takes the lock."""
    path = _secret_path()
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if not path.exists():
            path.write_text(secrets.token_hex(32))
            path.chmod(0o600)
    return path.read_text().strip()


def _parse_heard_at(raw) -> datetime:
    """When it was said, by the listener's clock; now if missing or unreadable.
    A spooled transcript replayed a day late keeps its true time, so it lands
    on the day it was spoken. An aware timestamp is folded into local time,
    which is what every other card carries."""
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip())
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone().replace(tzinfo=None)
            return parsed
        except ValueError:
            pass
    return datetime.now()


def _device_tag(raw) -> str:
    """`via:<device>` — the listening machine's name, made safe for a tag:
    lower-case letters, digits and dashes only, so it can never carry a comma
    or bracket into the card's front matter."""
    name = re.sub(r"[^a-z0-9]+", "-", str(raw or "").lower()).strip("-")[:40]
    return f"via:{name or 'unknown'}"


def _answer_command(text: str) -> str:
    """What the ear says back after a "hey exo" command. Only an
    acknowledgement for now: the command is on the record and nothing runs.
    A dispatcher that acts on commands goes here."""
    if not text:
        return "I'm listening, but I didn't catch a command."
    return "Got it."


KINDS = ("note", "command", "house", "spark")


def _route(kind: str, closed_by) -> str:
    """Where an utterance goes. A journal entry (a note) belongs to the
    Keeper; a "hey exo" command belongs to the ear bot; a "hi house" entry
    belongs to the house fairy; a "hey Spark" entry to Spark. Trigger words
    and a model-based classifier for commands are the ear bot's next step;
    today this is the whole table."""
    return {"command": "earbot", "house": "house", "spark": "spark"}.get(kind, "keeper")


# How a fairy the ear talks to sends the ear back to journaling: she says
# she wants to stop, in any words, and its reply ends with this marker. The
# reply door takes it off and answers `leave: true`, and the ear goes back.
# The ear itself catches "back to journal" said plainly (tools/ear/modes.py
# BACK_TO_JOURNAL); this is for everything else. Prompt that produced it:
# "every persona can interact with the ear to change it back if I don't say
# like the keyword. It can just understand what I'm saying."
LEAVE_MARKER = "[[journal]]"
LEAVE_RULE = (
    "If she wants to go back to journaling, or to stop talking to you for now, however she "
    "puts it, say a short goodbye and end your reply with " + LEAVE_MARKER + " so the ear "
    "switches back to her journal."
)


def _take_leave(words: str):
    """(the reply without the marker, whether it asked to go back)."""
    if LEAVE_MARKER not in words:
        return words, False
    return " ".join(words.replace(LEAVE_MARKER, " ").split()), True


# How Spark puts something on her screen by itself: its reply carries
# [[show: <what>]], where <what> is a session id, "all sessions" or
# "projects". The reply door takes the marker off and answers `show: {url,
# say}`, and the ear opens that page on her Mac. The page is worked out here
# by ear_show.py from the marker's words, the same as when she asks, so the
# model never writes an address. Prompt: asked "Should Spark be able to pull
# things up on your screen itself, from what it says back?", she said "Yes".
SHOW_MARKER = re.compile(r"\[\[show:\s*([^\]]{1,200})\]\]", re.IGNORECASE)
SHOW_RULE = (
    "If she asks to see something, or seeing it would help her, end your reply with "
    "[[show: <session id>]] to open one session on her screen, [[show: all sessions]] for "
    "every session, or [[show: projects]] for the Projects room. The ear opens it on her "
    "Mac; the marker itself is never read out."
)


def _take_show(words: str):
    """(the reply without any show marker, {url, say} for the first one, or None)."""
    found = SHOW_MARKER.search(words or "")
    if not found:
        return words, None
    import ear_show
    asked = found.group(1).strip()
    entry = store.read("bot_chats/index", {}).get(asked)
    if isinstance(entry, dict) and not entry.get("archived"):
        shown = {"url": f"/observatory/ask?conv={asked}",
                 "say": f"Opening {entry.get('title') or 'that session'}."}
    else:
        resolved = ear_show.resolve(f"pull up {asked}", model=False)
        shown = {"url": resolved["url"], "say": resolved["say"]}
    return " ".join(SHOW_MARKER.sub(" ", words).split()), shown


def _keeper_conversation():
    """The pinned Keeper session — the one true diary door, found the way
    scripts/keeper_rollover.py finds it: the open, pinned conversation whose
    bot is the keeper, newest first if there is somehow more than one."""
    index = store.read("bot_chats/index", {})
    candidates = [(cid, meta) for cid, meta in index.items()
                  if isinstance(meta, dict) and meta.get("bot") == "keeper"
                  and meta.get("pinned") and not meta.get("archived")]
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[1].get("last_at", ""), reverse=True)
    return candidates[0][0]


# How a spoken entry is handed to the Keeper. The Keeper has its own context
# and memory; this only says the channel is voice, so the reply is sized for
# the ear.
SPOKEN_FRAME = (
    "[Spoken aloud through the ear. Your reply will be read out loud: answer in "
    "one to three short plain sentences, no lists, no markdown.]\n\n{entry}"
)


def _ask_keeper(text: str):
    """Start the Keeper's turn on an entry. Returns ("pending", {conv, offset})
    when the turn is away — the listener polls /api/ear/reply for the words —
    or ("reply", sentence) when the Keeper can't take it right now, so the
    loop still closes out loud."""
    conv_id = _keeper_conversation()
    if not conv_id:
        return "reply", "Saved. The Keeper isn't awake right now."
    from routes import observatory
    result = observatory.begin_turn(conv_id, SPOKEN_FRAME.format(entry=text), record=False)
    if not result.get("ok"):
        if (result.get("body") or {}).get("busy"):
            return "reply", "Saved. The Keeper is busy right now."
        return "reply", "Saved. The Keeper couldn't be reached."
    return "pending", {"conv": conv_id, "offset": int(result.get("start_offset") or 0)}


# ---------------------------------------------------------------------------
# The house fairy: its session, made once, and how a request reaches it.
# ---------------------------------------------------------------------------

# How a spoken house request is handed to the house fairy.
HOUSE_FRAME = (
    "[Spoken aloud through the ear. Your reply will be read out loud: one or two "
    "short plain sentences, no lists, no markdown. " + LEAVE_RULE + "]\n\n{entry}"
)
HOUSE_MODEL = "haiku"         # fast: every request waits on this turn


def _house_command() -> str:
    """The command the house fairy runs, by full path, so it works from the
    Personal room's folder and the allowed-tools rule can name it exactly."""
    from pathlib import Path
    import sys
    build = Path(store.BUILD_DIR)
    python = build / "venv" / "bin" / "python3"
    return f"{python if python.exists() else sys.executable} {build / 'scripts' / 'house.py'}"


def _house_notes_path():
    return store.DATA_DIR / "home" / "house.md"


def _house_prompt():
    """Write the house session's system prompt: the persona with this
    install's command and the owner's home notes filled in. Written fresh
    before every turn, so an edit to her notes is known on the next request.
    Returns its path."""
    from pathlib import Path
    from routes import observatory
    persona = (Path(store.BUILD_DIR) / "claude-commands" / "house.md").read_text(encoding="utf-8")
    persona = persona.split("---", 2)[2] if persona.startswith("---") else persona
    try:
        notes = _house_notes_path().read_text(encoding="utf-8").strip()
    except OSError:
        notes = "(She hasn't written any notes about her home yet.)"
    text = persona.replace("{HOUSE_COMMAND}", _house_command()).replace("{HOME_NOTES}", notes)
    path = observatory._chats_dir() / "house_prompt.md"
    path.write_text(text.strip() + "\n", encoding="utf-8")
    return path


def _house_conversation(create: bool = True):
    """The house fairy's session — open, bot "house", newest first — made the
    first time it's needed: in the Personal room (never idle-checked, no
    asking gate), on the fast model, allowed to read and to run
    scripts/house.py and nothing else.

    Never pinned. The app takes "the pinned session" to mean the Keeper's
    (the Keeper tab opens it, the roster hoists it as the Keeper), so a
    pinned House took over her Keeper tab. One made pinned before that was
    known is unpinned here the first time it is found."""
    def find(index):
        candidates = [(cid, meta) for cid, meta in index.items()
                      if isinstance(meta, dict) and meta.get("bot") == "house"
                      and not meta.get("archived")]
        candidates.sort(key=lambda c: c[1].get("last_at", ""), reverse=True)
        return candidates[0][0] if candidates else None

    index = store.read("bot_chats/index", {})
    found = find(index)
    if found and index[found].get("pinned"):
        with store.mutate("bot_chats/index", {}) as stored:
            stored[found]["pinned"] = False
    if found or not create:
        return found
    from routes import observatory
    prompt = _house_prompt()
    conv_id = observatory.new_session("House", "personal", journal=False, model=HOUSE_MODEL)
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id].update({
            "bot": "house", "system_prompt_file": str(prompt),
            "allowed_tools": ["Read", f"Bash({_house_command()}:*)"],
        })
    return conv_id


def _is_house_conversation(conv_id: str) -> bool:
    entry = store.read("bot_chats/index", {}).get(conv_id)
    return isinstance(entry, dict) and entry.get("bot") == "house"


def _ask_house(text: str):
    """Start the house fairy's turn on a request, off the record. Returns
    ("pending", {conv, offset}) when the turn is away, or ("reply",
    sentence) when it can't be asked, so she still hears something."""
    if not text:
        return "reply", "I'm here. What would you like?"
    try:
        conv_id = _house_conversation()
        _house_prompt()
    except Exception as exc:
        print(f"ear: couldn't find or make the house session ({exc!r})", flush=True)
        return "reply", "I couldn't wake the house."
    from routes import observatory
    result = observatory.begin_turn(conv_id, HOUSE_FRAME.format(entry=text), record=False)
    if not result.get("ok"):
        if (result.get("body") or {}).get("busy"):
            return "reply", "The house is busy with the last thing. Try again in a moment."
        return "reply", "The house couldn't be reached."
    return "pending", {"conv": conv_id, "offset": int(result.get("start_offset") or 0)}


# ---------------------------------------------------------------------------
# Spark: her build partner (spark_session.py), for an hour at a time.
# ---------------------------------------------------------------------------

# How a spoken entry is handed to Spark. Her words go after the frame
# exactly as heard, because Spark passes them on to other sessions as hers.
# An entry closed by a minute of quiet, not by "send it", says so: it may be
# unfinished, and its reply is shown, not read out.
SPARK_FRAME = (
    "[Spoken aloud through the ear, in coding mode. {how} Her words follow exactly as "
    "transcribed; quote them, not this note, when you pass them on. " + LEAVE_RULE + " " + SHOW_RULE + "]\n\n{entry}"
)
SPARK_SENT = ("She said \"send it\". Your reply will be read out loud: one to three short "
              "plain sentences, no lists, no markdown.")
SPARK_QUIET = ("She didn't say \"send it\": the entry closed after a minute of quiet, so it may "
               "be unfinished or not meant for you yet. Your reply is shown on her screen, not "
               "read out: keep it short, and ask rather than act if it isn't clear.")


def _ask_spark(text: str, closed_by):
    """Give Spark an entry through its mailbox, as hers and off the record.
    The mailbox is what takes her words whether Spark is free (a turn starts
    now) or busy (they are handed in at its next step), so nothing she says
    to it in the hour is refused. Returns ("pending", {conv, offset, mail})
    — the reply door then waits for the reply that follows this very
    message — or ("reply", sentence) when it can't be asked."""
    if not text:
        return "reply", "I'm here. What's on your mind?"
    import peermail
    import spark_session
    from routes import observatory
    try:
        conv_id = spark_session.spark_conversation()
        log_path = observatory._chats_dir() / f"{conv_id}.jsonl"
        offset = log_path.stat().st_size if log_path.exists() else 0
        how = SPARK_QUIET if closed_by == "silence" else SPARK_SENT
        row = peermail.send(conv_id, SPARK_FRAME.format(how=how, entry=text), kind="B", record=False)
        observatory.drain_inbox(conv_id, fallback=True, now=True)
    except Exception as exc:
        print(f"ear: couldn't hand Spark the entry ({exc!r})", flush=True)
        return "reply", "Spark couldn't be reached."
    return "pending", {"conv": conv_id, "offset": offset, "mail": row["id"]}


def _reply_to_mail(conv_id: str, offset: int, mail_id: int):
    """None while Spark hasn't answered the mailbox message `mail_id`; its
    reply once it has: the first turn result written after that message
    appears in the chat (routes/observatory.py marks it with `mail_id`).
    Empty if the turn that read it ended without one."""
    from routes import observatory
    entry = store.read("bot_chats/index", {}).get(conv_id)
    if not isinstance(entry, dict):
        return ""
    try:
        with open(observatory._chats_dir() / f"{conv_id}.jsonl", "r", encoding="utf-8") as fh:
            fh.seek(max(0, int(offset)))
            tail = fh.read()
    except OSError:
        return None
    arrived = False
    for line in tail.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not arrived:
            arrived = event.get("type") == "user" and event.get("mail_id") == mail_id
        elif event.get("type") == "result":
            return str(event.get("result") or "").strip()
    if not arrived or observatory._effective_running(conv_id, entry):
        return None
    return ""


def _result_after(log_path, offset: int):
    """The turn's final text, read from the conversation log past the byte
    where the turn began; None if no result line has been written yet."""
    try:
        with open(log_path, "r", encoding="utf-8") as fh:
            fh.seek(max(0, int(offset)))
            tail = fh.read()
    except OSError:
        return None
    text = None
    for line in tail.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            text = str(event.get("result") or "")
    return text


def _keeper_reply(conv_id: str, offset: int):
    """None while the Keeper is still on it; its reply once the turn has
    ended (empty if the turn died without one)."""
    from routes import observatory
    entry = store.read("bot_chats/index", {}).get(conv_id)
    if not isinstance(entry, dict):
        return ""
    text = _result_after(observatory._chats_dir() / f"{conv_id}.jsonl", offset)
    if text is not None:
        return text.strip()
    if observatory._effective_running(conv_id, entry):
        return None
    return ""


def _record_reply(reply: str, answering: str, tags: list) -> None:
    """Keep what the Keeper said back as a K card answering the entry, so the
    exchange is on the record the way it was heard. Best-effort: a failure
    here must not lose the reply on its way to being spoken."""
    try:
        stream.record(who="K", body=reply, reply_to=answering, tags=tags)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# What happens to a finished entry, whichever listener sent it. The room's
# listener reaches these through the secret doors below; the phone page
# (routes/ear_phone.py) through its own logged-in doors. One body, so a new
# kind added here reaches every listener at once.
# ---------------------------------------------------------------------------

def receive(data: dict, device) -> tuple:
    """Take one finished entry — {text, kind, closed_by, heard_at, record} — and send
    it where it belongs. Returns (answer, status): {ok, id, reply} or
    {ok, id, pending: {conv, offset, card}} for a reply still being made."""
    text = str(data.get("text") or "").strip()
    kind = data.get("kind") if data.get("kind") in KINDS else "note"
    if not text and kind == "note":
        return {"error": "text required"}, 400
    closed_by = data.get("closed_by") if data.get("closed_by") in ("command", "silence") else None
    # A house or Spark entry is never journaled: straight to its fairy,
    # off the record, with no card.
    if kind in ("house", "spark"):
        answer = {"ok": True, "id": None, "kind": kind, "closed_by": closed_by or "command", "reply": ""}
        how, what = _ask_house(text) if kind == "house" else _ask_spark(text, closed_by)
        if how == "pending":
            answer["pending"] = {**what, "card": None, "kind": kind, "since": _now_ms()}
        else:
            answer["reply"] = what
        return answer, 200
    # Off the record (`record: false`, the phone's switch): the same as the
    # Keeper chat's — no card in the journal, and none for the Keeper's
    # answer, but the Keeper still hears it and answers. Since there is no
    # card to keep a silent entry, the Keeper is asked whichever way it closed.
    on_record = data.get("record") is not False
    cid = None
    if on_record:
        tags = ["voice", _device_tag(device)] + (["exo-command"] if kind == "command" else [])
        body = text or "(hey exo, then nothing)"
        try:
            cid = stream.record(who="B", body=body, tags=tags, ts=_parse_heard_at(data.get("heard_at")))
        except stream.StreamError as exc:
            return {"error": str(exc)}, 400
    answer = {"ok": True, "id": cid, "kind": kind, "closed_by": closed_by, "reply": ""}
    if not on_record:
        answer["off_record"] = True
    if _route(kind, closed_by) == "earbot":
        answer["reply"] = _answer_command(text)
    elif closed_by == "command" or not on_record:
        how, what = _ask_keeper(text)
        if how == "pending":
            answer["pending"] = {**what, "card": cid, "since": _now_ms()}
        else:
            answer["reply"] = what
    return answer, 200


# ---------------------------------------------------------------------------
# What a fairy is doing while she waits: its newest steps, in plain words.
# ---------------------------------------------------------------------------
# The ear's window shows them as a small rolling window, the way Claude Code
# shows each tool call as it happens: what it is, a peek at its output, and
# for an edit the lines taken out and put in. They come from the session's
# own chat log, read from where the entry went in (`offset`), through
# activityfeed.py — the same parser the Observatory's activity pane uses —
# on each reply poll. Prompts: "some kind of rolling movement of what Spark
# is doing, kind of like how Claude Code does"; "cutesy and pretty, with the
# added and subtracted code things that Claude Code does, and with all the
# tool calls and outputs".

STEPS_SHOWN = 8               # the newest this many steps travel with each poll
OUTPUT_LINES = 3              # how much of a step's output is shown
DIFF_LINES = 6                # how many removed / added lines an edit shows, each
_ACTIVITY_WINDOW = 256 * 1024 # at most this much of the log is read per poll


def _now_ms() -> str:
    """Now, in the same shape as tool_calls.at."""
    return datetime.now().isoformat(timespec="milliseconds")


def _short(text: str, limit: int = 48) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def step_words(name: str, target: str) -> str:
    """One tool call as a few plain words: "Reading ear.py", "Searching for
    LEAVE_MARKER", "Messaging a session". A command it doesn't recognise is
    shown as its first words."""
    import os
    target = str(target or "")
    first_path = target.split(" in ")[-1] if " in " in target else target
    file_name = os.path.basename(first_path.split()[0]) if first_path.split() else ""
    if name == "Read":
        return f"Reading {file_name}" if file_name else "Reading a file"
    if name in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        return f"Editing {file_name}" if file_name else "Editing a file"
    if name in ("Grep", "Glob"):
        pattern = target.split(" in ")[0] if " in " in target else target
        return f"Searching for {_short(pattern, 32)}" if pattern else "Searching"
    if name in ("WebSearch", "WebFetch"):
        return "Looking something up online"
    if name in ("Task", "Agent"):
        return "Asking a helper"
    if name == "Bash":
        for needle, words in (("peers.py send", "Messaging a session"), ("peers.py", "Looking at the other sessions"),
                              ("spinoff_open", "Starting a session"), ("spinoff_brief", "Writing a brief for a session"),
                              ("build_log.py add", "Filing it in the build log"), ("build_log.py", "Reading the build log"),
                              ("request_input", "Writing her a question"), ("exo_query", "Looking in the database"),
                              ("git ", "Checking the code's history"), ("pytest", "Running the tests")):
            if needle in target:
                return words
        command = re.sub(r"^(?:cd \S+ && )?(?:\S*/)?(?:venv/bin/)?python3? (?:-m )?(?:scripts/)?", "", target.strip())
        return f"Running {_short(command, 40)}" if command else "Running a command"
    return _short(name, 32)


def _lines(text, limit: int) -> list:
    lines = [line.rstrip() for line in str(text or "").splitlines() if line.strip()]
    return [_short(line, 90) for line in lines[:limit]]


def _diff(name: str, raw_input) -> list:
    """An edit's change as [{"sign": "-"|"+", "text"}]: the lines it takes
    out, then the lines it puts in (a new file: its first lines, all "+").
    Empty for anything else, or when the input was cut and can't be read."""
    try:
        given = json.loads(raw_input) if raw_input else {}
    except ValueError:
        return []
    if not isinstance(given, dict):
        return []
    if name in ("Edit", "MultiEdit"):
        edits = given.get("edits") if name == "MultiEdit" else [given]
        old = "\n".join(str(e.get("old_string") or "") for e in edits or [] if isinstance(e, dict))
        new = "\n".join(str(e.get("new_string") or "") for e in edits or [] if isinstance(e, dict))
        return ([{"sign": "-", "text": line} for line in _lines(old, DIFF_LINES)]
                + [{"sign": "+", "text": line} for line in _lines(new, DIFF_LINES)])
    if name == "Write":
        return [{"sign": "+", "text": line} for line in _lines(given.get("content"), DIFF_LINES)]
    return []


def working_steps(conv_id: str, offset) -> list:
    """The newest STEPS_SHOWN steps the session has taken since byte
    `offset` of its chat log, oldest first, each {"words", "done", "error",
    "output": [first lines], "diff": [...]}. Only its own steps, not a
    helper's inside them. Empty if the log can't be read: this is a nicety,
    never a reason the reply poll fails."""
    try:
        import activityfeed
        from routes import observatory
        events, _start, _next, _clipped = activityfeed.read_since(
            observatory._chats_dir() / f"{conv_id}.jsonl", max(0, int(offset or 0)), _ACTIVITY_WINDOW)
    except Exception:
        return []
    calls, results = [], {}
    for event in events:
        if event.get("parent"):
            continue
        if event.get("kind") == "call":
            calls.append(event)
        elif event.get("kind") == "result":
            results[event.get("id")] = event
    steps = []
    for call in calls[-STEPS_SHOWN:]:
        result = results.get(call.get("id"))
        steps.append({
            "words": step_words(call.get("name"), call.get("target")),
            "done": result is not None,
            "error": bool(result and result.get("is_error")),
            "output": _lines(result.get("output"), OUTPUT_LINES) if result else [],
            "diff": _diff(call.get("name"), call.get("input")),
        })
    return steps


def reply(data: dict, device) -> tuple:
    """Whether the reply to an entry sent earlier — {conv, offset, card}, or
    {conv, offset, mail} for one sent through the mailbox (Spark) — has
    been made yet: ({done: false, steps}, 200) — `steps` what it's doing now,
    when the pending carried `since` — or ({done: true, reply}, 200), with
    `leave: true` when the fairy asked the ear to go back to journaling."""
    conv_id = str(data.get("conv") or "")
    card = str(data.get("card") or "")
    if not conv_id:
        return {"error": "conv required"}, 400
    if data.get("mail") is not None:
        words = _reply_to_mail(conv_id, data.get("offset") or 0, int(data["mail"]))
    else:
        words = _keeper_reply(conv_id, data.get("offset") or 0)
    if words is None:
        waiting = {"done": False}
        if data.get("since"):
            waiting["steps"] = working_steps(conv_id, data.get("offset") or 0)
        return waiting, 200
    words, leave = _take_leave(words)
    words, shown = _take_show(words)
    # Keep the Keeper's answer under the entry — never House's or Spark's:
    # those conversations stay out of the journal (a Spark entry has no card).
    if words and card and not _is_house_conversation(conv_id):
        _record_reply(words, answering=card, tags=["voice", _device_tag(device)])
    answer = {"done": True, "reply": words}
    if leave:
        answer["leave"] = True
    if shown:
        answer["show"] = shown
    return answer, 200


def delete(data: dict) -> tuple:
    """Take a spoken entry — {card} — back out of the journal, the Keeper's
    answer to it along with it: left behind it would be a reply hanging
    under nothing."""
    card = str(data.get("card") or "").strip()
    if not card:
        return {"error": "card required"}, 400
    try:
        entry = stream.read_card(card)
    except Exception:
        # Already gone is the outcome she asked for, so it isn't an error.
        return {"ok": True, "gone": True}, 200
    # Only ever a card the ear itself made. The room ear's secret is the
    # listening machine's, not the owner's, so this must not become a way
    # to delete anything else in the journal.
    if "voice" not in (entry.tags or []):
        return {"error": "not an entry from the ear"}, 403
    answers = [c.id for c in stream.load_day_cards(entry.ts[:10])
               if c.reply_to == card and c.id != card]
    try:
        for answer in answers:
            stream.delete_card(answer, by="ear")
        stream.delete_card(card, by="ear")
    except stream.StreamError as exc:
        # A card older than a day is locked and cannot be taken back.
        return {"error": str(exc)}, 409
    return {"ok": True, "deleted": [card] + answers}, 200


def show(data: dict) -> tuple:
    """What to put on her screen for a spoken request to see something —
    {text} — as ({ok, what, url, say}, 200). The url is always a page of
    this app (ear_show.py makes it), never anything from her words but a
    session id taken from the session index."""
    text = str(data.get("text") or "").strip()
    if not text:
        return {"error": "text required"}, 400
    import ear_show
    return {"ok": True, **ear_show.resolve(text)}, 200


def register(app):

    @app.route("/api/ear/heard", methods=["POST"])
    def ear_heard():
        # Exempt from the session gate (see public_config), so it authenticates
        # itself: the secret in the body must match ear_secret exactly.
        data = request.get_json(silent=True) or {}
        if not hmac.compare_digest(_secret(), str(data.get("secret") or "")):
            return jsonify({"error": "forbidden"}), 403
        answer, status = receive(data, data.get("device"))
        return jsonify(answer), status

    @app.route("/api/ear/reply", methods=["POST"])
    def ear_reply():
        # The listener asks, every couple of seconds, whether the Keeper has
        # answered the entry it sent. Same secret as the heard door.
        data = request.get_json(silent=True) or {}
        if not hmac.compare_digest(_secret(), str(data.get("secret") or "")):
            return jsonify({"error": "forbidden"}), 403
        answer, status = reply(data, data.get("device"))
        return jsonify(answer), status

    @app.route("/api/ear/delete", methods=["POST"])
    def ear_delete():
        # Take an entry back out of the journal, asked for from the listening
        # page's own list. Same secret as the heard door.
        data = request.get_json(silent=True) or {}
        if not hmac.compare_digest(_secret(), str(data.get("secret") or "")):
            return jsonify({"error": "forbidden"}), 403
        answer, status = delete(data)
        return jsonify(answer), status

    @app.route("/api/ear/hearing/health")
    def ear_hearing_health():
        # Whether the hearing door below can answer now. Asking also starts
        # this machine's model loading when the Mac can't hear, so the ear's
        # first stretch doesn't wait for it. Same secret, in a header.
        if not hmac.compare_digest(_secret(), request.headers.get("X-Ear-Secret") or ""):
            return jsonify({"error": "forbidden"}), 403
        ready = ear_hearing.ready()
        if not ready:
            ear_hearing.warm()
        return jsonify({"ok": True, "ready": ready, **mac_hearing.status()})

    @app.route("/api/ear/hearing/hear", methods=["POST"])
    def ear_hearing_hear():
        # Hear for a room ear that can't (one on Linux): the body is bare
        # 16-bit sound, 16,000 samples a second, the same as the Mac's own
        # hear.py takes. The Mac's Parakeet hears it when the Mac is awake,
        # else this machine's (ear_hearing.hear decides).
        if not hmac.compare_digest(_secret(), request.headers.get("X-Ear-Secret") or ""):
            return jsonify({"error": "forbidden"}), 403
        sound = request.get_data()
        if not sound or len(sound) % 2 or len(sound) > HEARING_SOUND_LIMIT:
            return jsonify({"error": "bad sound"}), 400
        try:
            return jsonify({"text": ear_hearing.hear(sound)})
        except ear_hearing.HearingError as exc:
            return jsonify({"error": str(exc)}), 503

    @app.route("/api/ear/notices", methods=["POST"])
    def ear_notices():
        # What is waiting on her right now (notices.py): sessions with
        # questions, a sudo password, a file to edit or a command to approve.
        # The ear asks every half minute, and that poll is the watcher. Same
        # secret as the heard door.
        data = request.get_json(silent=True) or {}
        if not hmac.compare_digest(_secret(), str(data.get("secret") or "")):
            return jsonify({"error": "forbidden"}), 403
        import notices
        waiting = notices.waiting()
        return jsonify({"ok": True, "notices": waiting, "sessions": notices.active(waiting_list=waiting)})

    @app.route("/api/ear/show", methods=["POST"])
    def ear_show_door():
        # "Pull up my coding sessions": which page to open on her screen, and
        # what to say. The ear opens it in her browser. Same secret as the
        # heard door.
        data = request.get_json(silent=True) or {}
        if not hmac.compare_digest(_secret(), str(data.get("secret") or "")):
            return jsonify({"error": "forbidden"}), 403
        answer, status = show(data)
        return jsonify(answer), status

    @app.route("/api/ear/setup")
    def ear_setup():
        # Behind the normal gate: only the logged-in owner sees the secret.
        return jsonify({
            "url": request.host_url.rstrip("/"),
            "secret": _secret(),
            "run": "./venv/bin/python3 ear.py --url <url> --secret <secret>",
        })
