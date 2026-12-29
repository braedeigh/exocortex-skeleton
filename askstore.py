"""Ask's chats, kept in the database — the plain chat page that works like claude.ai.

**What this is, in plain English.** Ask is a page for asking questions the way
you would in browser Claude: a list of past chats, one conversation at a time,
web search on. This file is where those chats live:

  - `ask_chats` — one row per chat: its title, when it was started and last
    used, which model it runs on, and whether a reply is being written now.
  - `ask_messages` — one row per message, hers and Claude's, in order. A reply
    also keeps the web pages it drew on and the Claude Code session id it
    left behind, which is what the next question, a Retry or an Edit
    branches from.

Files she attaches sit on disk beside the database, under
`<data dir>/ask_uploads/<chat id>/`, and go when the chat goes.

The one or two lines Ask knows about her, and the model it uses, are a small
data file, `ask_profile.json` in the data dir — editable from the page — so
nothing about her is written into code.

Touches: sqlstore.py (the two tables, rung 63), askturn.py (runs a reply and
writes it here), routes/ask.py (the page's API), scripts/ask_turn.py (the
process a reply runs in), tests/test_ask.py.
"""
import json
import os
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path

import sqlstore
import store

# The profile file's name in the data dir, and what it holds before she edits
# it. Generic on purpose: her own words live in her data file, not here.
PROFILE_NAME = "ask_profile"
PROFILE_DEFAULTS = {"name": "", "about": "", "model": "sonnet"}
MODEL_CHOICES = ("sonnet", "opus", "haiku")
_ABOUT_MAX = 600
_NAME_MAX = 60
_TITLE_MAX = 80

_CHAT_COLUMNS = ("id", "title", "titled_by_hand", "created_at", "updated_at", "model",
                 "running", "turn_pid", "stop_requested")
_MESSAGE_COLUMNS = ("id", "chat_id", "role", "body", "attachments", "sources",
                    "session_id", "status", "error", "created_at")
_CHAT_ID_RE = re.compile(r"^[a-f0-9]{12}$")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def valid_chat_id(chat_id):
    return isinstance(chat_id, str) and bool(_CHAT_ID_RE.match(chat_id))


# --- Talking to the database ------------------------------------------------
# One short-lived connection per call, the house rule (sqlstore._connect).

def _run(sql, args=()):
    conn = sqlstore.open_db()
    try:
        return conn.execute(sql, args)
    finally:
        conn.close()


def _one(sql, args=()):
    conn = sqlstore.open_db()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _all(sql, args=()):
    conn = sqlstore.open_db()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _chat(row):
    if row is None:
        return None
    found = dict(zip(_CHAT_COLUMNS, row))
    found["running"] = bool(found["running"])
    found["titled_by_hand"] = bool(found["titled_by_hand"])
    found["stop_requested"] = bool(found["stop_requested"])
    return found


def _message(row):
    found = dict(zip(_MESSAGE_COLUMNS, row))
    for key in ("attachments", "sources"):
        try:
            found[key] = json.loads(found[key] or "[]")
        except ValueError:
            found[key] = []
    return found


_SELECT_CHAT = "SELECT " + ", ".join(_CHAT_COLUMNS) + " FROM ask_chats"
_SELECT_MESSAGE = "SELECT " + ", ".join(_MESSAGE_COLUMNS) + " FROM ask_messages"


# --- Chats ------------------------------------------------------------------

def title_from(text):
    """A first title for a chat: the start of her first question, on one line.
    The turn host swaps in a short written title once the first reply is done
    (askturn.write_title), unless she has renamed the chat by then."""
    line = " ".join((text or "").split())
    if len(line) <= 48:
        return line or "New chat"
    cut = line[:48].rsplit(" ", 1)[0]
    return (cut or line[:48]) + "…"


def create_chat(title="", model=None):
    """Start an empty chat. Returns it."""
    chat_id = secrets.token_hex(6)
    at = _now()
    _run("INSERT INTO ask_chats (id, title, created_at, updated_at, model)"
         " VALUES (?, ?, ?, ?, ?)", (chat_id, title, at, at, model))
    return get_chat(chat_id)


def get_chat(chat_id):
    return _chat(_one(_SELECT_CHAT + " WHERE id = ?", (chat_id,)))


def list_chats(search=None, limit=300):
    """Every chat, the most recently used first. `search` matches the title or
    the words of any message in it, ignoring case."""
    if search and search.strip():
        like = "%" + search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = _all(
            _SELECT_CHAT + " WHERE title LIKE ? ESCAPE '\\' OR id IN ("
            "  SELECT chat_id FROM ask_messages WHERE body LIKE ? ESCAPE '\\')"
            " ORDER BY updated_at DESC LIMIT ?", (like, like, limit))
    else:
        rows = _all(_SELECT_CHAT + " ORDER BY updated_at DESC LIMIT ?", (limit,))
    return [_chat(row) for row in rows]


def rename_chat(chat_id, title, by_hand=True):
    """Set a chat's title. Her rename sticks: an automatic title (by_hand
    False) never overwrites one she typed."""
    title = " ".join((title or "").split())[:_TITLE_MAX]
    if not title:
        return False
    if by_hand:
        cur = _run("UPDATE ask_chats SET title = ?, titled_by_hand = 1 WHERE id = ?",
                   (title, chat_id))
    else:
        cur = _run("UPDATE ask_chats SET title = ? WHERE id = ? AND titled_by_hand = 0",
                   (title, chat_id))
    return cur.rowcount > 0


def delete_chat(chat_id):
    """Remove a chat, its messages and its attached files."""
    conn = sqlstore.open_db()
    try:
        sqlstore.begin_immediate(conn)
        conn.execute("DELETE FROM ask_messages WHERE chat_id = ?", (chat_id,))
        gone = conn.execute("DELETE FROM ask_chats WHERE id = ?", (chat_id,)).rowcount
        conn.execute("COMMIT")
    finally:
        conn.close()
    shutil.rmtree(uploads_dir(chat_id), ignore_errors=True)
    return gone > 0


def set_model(chat_id, model):
    _run("UPDATE ask_chats SET model = ? WHERE id = ?", (model, chat_id))


def touch(chat_id):
    _run("UPDATE ask_chats SET updated_at = ? WHERE id = ?", (_now(), chat_id))


# --- A reply in flight --------------------------------------------------------
# `running` is claimed in one UPDATE that only succeeds on an idle chat, so two
# sends at once (two tabs, a double tap) can't start two replies.

def claim_turn(chat_id):
    cur = _run("UPDATE ask_chats SET running = 1, stop_requested = 0, turn_pid = NULL,"
               " updated_at = ? WHERE id = ? AND running = 0", (_now(), chat_id))
    return cur.rowcount > 0


def set_turn_pid(chat_id, pid):
    _run("UPDATE ask_chats SET turn_pid = ? WHERE id = ?", (pid, chat_id))


def request_stop(chat_id):
    _run("UPDATE ask_chats SET stop_requested = 1 WHERE id = ? AND running = 1", (chat_id,))


def stop_requested(chat_id):
    row = _one("SELECT stop_requested FROM ask_chats WHERE id = ?", (chat_id,))
    return bool(row and row[0])


def release_turn(chat_id):
    _run("UPDATE ask_chats SET running = 0, stop_requested = 0, turn_pid = NULL,"
         " updated_at = ? WHERE id = ?", (_now(), chat_id))


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError, TypeError):
        return False
    return True


def settle_dead_turn(chat):
    """Notice a reply whose host process died without finishing: release the
    chat and say so on the reply, instead of leaving it "thinking" forever.
    A host that hasn't written its pid yet is given the benefit of the doubt.
    Returns the chat as it now stands."""
    if not chat or not chat["running"] or not chat["turn_pid"] or _pid_alive(chat["turn_pid"]):
        return chat
    last = last_message(chat["id"])
    if last and last["role"] == "assistant" and last["status"] == "pending":
        finish_reply(last["id"], last["body"], last["sources"], None, "error",
                     "The reply stopped part-way (its process ended).")
    release_turn(chat["id"])
    return get_chat(chat["id"])


# --- Messages -----------------------------------------------------------------

def messages(chat_id):
    return [_message(row) for row in _all(
        _SELECT_MESSAGE + " WHERE chat_id = ? ORDER BY id", (chat_id,))]


def last_message(chat_id):
    row = _one(_SELECT_MESSAGE + " WHERE chat_id = ? ORDER BY id DESC LIMIT 1", (chat_id,))
    return _message(row) if row else None


def get_message(message_id):
    row = _one(_SELECT_MESSAGE + " WHERE id = ?", (message_id,))
    return _message(row) if row else None


def add_message(chat_id, role, body, attachments=(), status="done"):
    cur = _run(
        "INSERT INTO ask_messages (chat_id, role, body, attachments, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (chat_id, role, body, json.dumps(list(attachments)), status, _now()))
    touch(chat_id)
    return cur.lastrowid


def edit_message(message_id, body):
    _run("UPDATE ask_messages SET body = ? WHERE id = ?", (body, message_id))


def delete_messages_after(chat_id, message_id):
    """Drop every message after `message_id` — what Retry and Edit do to the
    replies they replace."""
    _run("DELETE FROM ask_messages WHERE chat_id = ? AND id > ?", (chat_id, message_id))


def finish_reply(message_id, body, sources, session_id, status, error=None):
    _run("UPDATE ask_messages SET body = ?, sources = ?, session_id = ?, status = ?,"
         " error = ? WHERE id = ?",
         (body, json.dumps(list(sources or [])), session_id, status, error, message_id))


def resume_point(chat_id, before_id):
    """The Claude Code session to continue from for a question asked at
    `before_id`: the one left by the newest reply before it that has one.
    None means the conversation starts fresh."""
    row = _one("SELECT session_id FROM ask_messages WHERE chat_id = ? AND id < ?"
               " AND role = 'assistant' AND session_id IS NOT NULL"
               " ORDER BY id DESC LIMIT 1", (chat_id, before_id))
    return row[0] if row else None


# --- Attached files -----------------------------------------------------------
# Kept as plain files, named `<n>-<safe name>`, so the reply's host can read
# them back and the page can show them. The kinds Ask can hand to Claude:
# pictures and PDFs as themselves, anything that reads as text as text.

IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
               "gif": "image/gif", "webp": "image/webp"}
PDF_TYPE = "application/pdf"
UPLOAD_MAX_BYTES = 20 * 1024 * 1024
IMAGE_MAX_BYTES = 5 * 1024 * 1024
TEXT_MAX_BYTES = 400 * 1024


def uploads_dir(chat_id):
    return Path(store.DATA_DIR) / "ask_uploads" / chat_id


def _safe_name(name):
    base = Path(name or "file").name
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" .") or "file"
    return base[:100]


def kind_of(name, data):
    """'image', 'pdf' or 'text' — what Ask will hand Claude this file as — or
    None for a kind it can't read."""
    ext = Path(name).suffix.lower().lstrip(".")
    if ext in IMAGE_TYPES:
        return "image"
    if ext == "pdf" or data[:5] == b"%PDF-":
        return "pdf"
    if b"\x00" in data[:4096]:
        return None
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return "text"


def save_upload(chat_id, name, data):
    """Keep one attached file. Returns its record ({id, name, kind, size}), or
    raises ValueError with words she can read."""
    if len(data) > UPLOAD_MAX_BYTES:
        raise ValueError("That file is too big (the limit is 20 MB).")
    kind = kind_of(name, data)
    if kind is None:
        raise ValueError("Ask can read pictures, PDFs and text files, not this kind yet.")
    if kind == "image" and len(data) > IMAGE_MAX_BYTES:
        raise ValueError("That picture is too big (the limit is 5 MB).")
    if kind == "text" and len(data) > TEXT_MAX_BYTES:
        raise ValueError("That text file is too long (the limit is 400 KB).")
    folder = uploads_dir(chat_id)
    folder.mkdir(parents=True, exist_ok=True)
    number = 1 + max((int(p.name.split("-", 1)[0]) for p in folder.iterdir()
                      if p.name.split("-", 1)[0].isdigit()), default=0)
    file_id = f"{number}-{_safe_name(name)}"
    (folder / file_id).write_bytes(data)
    return {"id": file_id, "name": Path(name).name or file_id, "kind": kind, "size": len(data)}


def upload_path(chat_id, file_id):
    """Where an attached file is, or None — refusing any id that would step
    outside the chat's own folder."""
    if not valid_chat_id(chat_id) or "/" in file_id or file_id.startswith("."):
        return None
    path = uploads_dir(chat_id) / file_id
    return path if path.is_file() else None


# --- What Ask knows about her -------------------------------------------------

def profile():
    saved = store.read(PROFILE_NAME, {})
    found = dict(PROFILE_DEFAULTS)
    if isinstance(saved, dict):
        found.update({k: saved[k] for k in PROFILE_DEFAULTS if isinstance(saved.get(k), str)})
    if found["model"] not in MODEL_CHOICES:
        found["model"] = PROFILE_DEFAULTS["model"]
    return found


def save_profile(changes):
    """Save the fields she edited; anything unknown is ignored."""
    with store.mutate(PROFILE_NAME, {}) as saved:
        if "name" in changes:
            saved["name"] = " ".join(str(changes["name"]).split())[:_NAME_MAX]
        if "about" in changes:
            saved["about"] = str(changes["about"]).strip()[:_ABOUT_MAX]
        if "model" in changes and changes["model"] in MODEL_CHOICES:
            saved["model"] = changes["model"]
    return profile()
