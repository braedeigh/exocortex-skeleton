#!/usr/bin/env python3
"""
notebookdb.py — notebooks: notes kept word for word, like the journal, but in
their own section.

**What this is.** A notebook is a place the owner keeps notes about one thing
(a book she's writing, say) the way the journal keeps her day: every message
she types into it is saved as she typed it, with its time, automatically, and
never tidied. But a notebook entry is NOT a journal card. Entries live in
their own tables, so they never appear on the journal page, in the Keeper's
day reads, or in the nightly filing. The design of record is
`docs/notebooks.md`.

What a notebook carries over from the journal (`docs/journal-database.md`):

  - the 24-hour rule: an entry can be edited or deleted for 24 hours after it
    was saved, then never, enforced by SQLite triggers (the same trigger text
    as the journal's, built by `journaldb.lock_triggers`);
  - every edit leaves a before/after row in an append-only table;
  - a fingerprint per entry (sha256 of speaker, time and words — the same
    `journaldb.fingerprint`);
  - saving never fails because of the database: a write that can't happen
    goes to a holding file in the vault and is drained on the next write and
    by the reconciler's minute cron;
  - an hourly text export into the vault's git (`export` / `load` here,
    called from the vault's `scripts/exo_db_dumps.py`).

Each notebook names a markdown file in the vault (`out_file`, relative to the
vault root). After every write that file is redrawn from the rows: the
notebook's header, then each entry under a bold time line, the owner's words
as `> ` block quotes. The file is a view — never edited by hand.

Notebooks are rows (`define`), never named in code.

The tables:

    notebooks             one row per notebook: name, file, header
    notebook_entries      one row per entry       editable 24h, then frozen
    notebook_entry_edits  before/after of each edit  append-only

Standard library only, like the rest of `tools/stream/`, so the reconciler's
cron can drain the holding file with the system python3.

Touches: `journaldb.py` (the shared lock rule, fingerprint, clock and database
lookup), `journal_export.py` (the export's file helpers), `sqlstore.py` (rung
62 builds these tables in the live database), `routes/notebooks.py` (the
notebook page's API), `routes/observatory.py` (a notebook chat's capture),
`reconcile_transcripts.py` (the minute drain).

Prompt: "make my notes kinda work the same as the journal, where I can journal
the notes the same way as the journal" — in their own section.
"""
import argparse
import fcntl
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import journaldb  # noqa: E402


class NotebookError(Exception):
    """A caller-facing problem: an unknown notebook, empty words, a missing
    entry, a locked one. Routes turn these into a clean message."""


# --------------------------------------------------------------------------------
# The schema. Every statement is IF NOT EXISTS, so running it again is a no-op.
# --------------------------------------------------------------------------------

SLUG_RE = re.compile(r"^[a-z0-9-]{1,40}$")
# date . HHMM + speaker letter + optional counter — the journal's id shape.
ENTRY_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.\d{4}[bks]\d*$")
VALID_WHO = ("B", "K", "S")

# How a kept session reply is introduced in the rendered file, when a notebook
# doesn't set its own words (its kept_intro / kept_reply columns).
DEFAULT_KEPT_INTRO = "[A session's words, kept because she chose them:]"
DEFAULT_KEPT_REPLY = "[Her own words with it:]"

SCHEMA = [
    # One row per notebook. The slug is its name in urls and on a chat.
    """CREATE TABLE IF NOT EXISTS notebooks (
        slug TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        -- The markdown file it renders to, relative to the vault root.
        out_file TEXT NOT NULL,
        -- The static text at the top of that file, above the entries.
        header TEXT NOT NULL DEFAULT '',
        -- The bracketed lines that introduce a kept session reply and her
        -- words with it, in the file. NULL uses the defaults in notebookdb.py.
        kept_intro TEXT,
        kept_reply TEXT,
        created_at TEXT NOT NULL
    )""",

    # One row per entry. The id is the journal's readable shape
    # (`2026-12-02.2302b`); ids are unique across every notebook and never
    # reused, even after a delete.
    """CREATE TABLE IF NOT EXISTS notebook_entries (
        id TEXT PRIMARY KEY,
        notebook TEXT NOT NULL REFERENCES notebooks(slug),
        -- B the owner, K a session's words she chose to keep, S context.
        who TEXT NOT NULL CHECK (who IN ('B', 'K', 'S')),
        -- The moment it was said, local 'YYYY-MM-DD HH:MM:SS'.
        said_at TEXT NOT NULL,
        body TEXT NOT NULL,
        -- A short note on what it's about, shown in brackets after the time.
        label TEXT,
        -- sha256 of who, said_at and body (journaldb.fingerprint).
        fingerprint TEXT NOT NULL,
        -- How it came in: chat, web, highlight, import, cli.
        door TEXT,
        -- The Observatory conversation it was said in, if any.
        session TEXT,
        -- The entry this one answers or adds to: her words with a kept
        -- session reply, or a later note on a locked entry.
        reply_to TEXT REFERENCES notebook_entries(id),
        -- Order among entries said in the same second (import, a quote and
        -- her note on it). Set on insert, one more than the largest so far.
        seq INTEGER NOT NULL UNIQUE,
        -- When this row was written. The 24-hour lock runs from here and it
        -- never changes. Imported entries carry said_at here.
        saved_at TEXT NOT NULL,
        deleted_at TEXT,
        deleted_by TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS notebook_entries_by_notebook ON notebook_entries (notebook, said_at, seq)",
    "CREATE INDEX IF NOT EXISTS notebook_entries_by_fingerprint ON notebook_entries (fingerprint)",

    """CREATE TABLE IF NOT EXISTS notebook_entry_edits (
        id INTEGER PRIMARY KEY,
        entry_id TEXT NOT NULL REFERENCES notebook_entries(id),
        edited_at TEXT NOT NULL,
        by TEXT NOT NULL,
        before TEXT NOT NULL,
        after TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS notebook_entry_edits_by_entry ON notebook_entry_edits (entry_id, edited_at)",

    # The 24-hour lock, the journal's own rule (journaldb.lock_triggers).
    *journaldb.lock_triggers(
        "notebook_entries",
        "id, notebook, who, said_at, body, label, fingerprint, reply_to, deleted_at",
        "entry"),
    *journaldb.append_only_triggers("notebook_entry_edits"),
]

TABLES = ("notebooks", "notebook_entries", "notebook_entry_edits")
ENTRY_COLUMNS = ("id", "notebook", "who", "said_at", "body", "label", "fingerprint", "door",
                 "session", "reply_to", "seq", "saved_at", "deleted_at", "deleted_by")
NOTEBOOK_COLUMNS = ("slug", "name", "out_file", "header", "kept_intro", "kept_reply", "created_at")


def create_schema(conn: sqlite3.Connection) -> None:
    for statement in SCHEMA:
        conn.execute(statement)


# --------------------------------------------------------------------------------
# Finding and opening the database, and the vault.
# --------------------------------------------------------------------------------

def content_root() -> Path:
    """The vault's content folder (tulku/), the way the journal engine finds
    it: TULKU_STREAM_ROOT, else EXOCORTEX_CONTENT_DIR."""
    for name in ("TULKU_STREAM_ROOT", "EXOCORTEX_CONTENT_DIR"):
        if os.environ.get(name):
            return Path(os.environ[name])
    raise NotebookError("cannot locate the vault: set TULKU_STREAM_ROOT or EXOCORTEX_CONTENT_DIR")


def _db_file(root: Path, db_file: Optional[Path]) -> Path:
    # Looked up on the module each call, so a test that re-points the
    # journal's database lookup moves this one too.
    return Path(db_file) if db_file else journaldb.db_path(root)


def connect(path: Path) -> sqlite3.Connection:
    """Open exo.db with the journal's pragmas, building the notebook tables
    if they aren't there yet (a new database, a test; the live one gets them
    from the ladder's rung 62)."""
    conn = sqlite3.connect(str(path), timeout=journaldb.BUSY_MS / 1000, isolation_level=None)
    try:
        conn.execute(f"PRAGMA busy_timeout={journaldb.BUSY_MS}")
        conn.execute("PRAGMA foreign_keys=ON")
        present = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN (?, ?, ?)",
            TABLES).fetchone()[0]
        if present < len(TABLES):
            journaldb.begin_immediate(conn)
            try:
                create_schema(conn)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
    except BaseException:
        conn.close()
        raise
    return conn


def holding_path(root: Path) -> Path:
    """Entries waiting for the database — inside the vault, beside the
    journal's own holding file, so a held entry is in the hourly commit."""
    return Path(root) / "_system" / "data" / "notebook_holding.jsonl"


def safe_out_path(root: Path, out_file: str) -> Path:
    """Where a notebook's file goes: `out_file` under the vault root (the
    content folder's parent). Refuse any path that escapes the vault."""
    vault = Path(root).resolve().parent
    target = (vault / out_file).resolve()
    if not out_file or target == vault or vault not in target.parents:
        raise NotebookError(f"notebook file {out_file!r} is outside the vault")
    return target


# The failures that send an entry to the holding file instead of the database.
_DB_FAILURES = (sqlite3.Error, OSError)


def _is_lock_refusal(exc: Exception) -> bool:
    return "locked: saved more than 24 hours ago" in str(exc)


# --------------------------------------------------------------------------------
# Notebooks: defining one, reading them.
# --------------------------------------------------------------------------------

def define(root: Path, slug: str, name: str, out_file: str, header: str = "",
           kept_intro: Optional[str] = None, kept_reply: Optional[str] = None,
           db_file: Optional[Path] = None) -> None:
    """Make a notebook, or change an existing one's name, file, header or
    kept-reply wording. Its entries are never touched."""
    if not SLUG_RE.match(slug or ""):
        raise NotebookError(f"notebook slug must be lowercase letters, digits and dashes: {slug!r}")
    if not (name or "").strip():
        raise NotebookError("a notebook needs a name")
    safe_out_path(root, out_file)
    conn = connect(_db_file(root, db_file))
    try:
        journaldb.begin_immediate(conn)
        try:
            conn.execute(
                "INSERT INTO notebooks (slug, name, out_file, header, kept_intro, kept_reply, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(slug) DO UPDATE SET name = excluded.name,"
                " out_file = excluded.out_file, header = excluded.header,"
                " kept_intro = excluded.kept_intro, kept_reply = excluded.kept_reply",
                (slug, name.strip(), out_file, header, kept_intro, kept_reply, journaldb.now_text()))
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def get_notebook(conn, slug: str) -> Optional[dict]:
    row = conn.execute(f"SELECT {', '.join(NOTEBOOK_COLUMNS)} FROM notebooks WHERE slug = ?",
                       (slug,)).fetchone()
    return dict(zip(NOTEBOOK_COLUMNS, row)) if row else None


def list_notebooks(conn) -> List[dict]:
    """Every notebook, by name, with when its newest live entry was said and
    how many live entries it has."""
    out = []
    for row in conn.execute(
            f"SELECT {', '.join('n.' + c for c in NOTEBOOK_COLUMNS)},"
            " (SELECT MAX(said_at) FROM notebook_entries e WHERE e.notebook = n.slug"
            "   AND e.deleted_at IS NULL),"
            " (SELECT COUNT(*) FROM notebook_entries e WHERE e.notebook = n.slug"
            "   AND e.deleted_at IS NULL)"
            " FROM notebooks n ORDER BY n.name"):
        notebook = dict(zip(NOTEBOOK_COLUMNS, row[:len(NOTEBOOK_COLUMNS)]))
        notebook["last_said_at"], notebook["entries"] = row[len(NOTEBOOK_COLUMNS):]
        out.append(notebook)
    return out


# --------------------------------------------------------------------------------
# Reading entries back.
# --------------------------------------------------------------------------------

def fetch_entries(conn, where: str = "deleted_at IS NULL", params=()) -> List[dict]:
    """Entry rows as dicts, oldest first (by time, then the order they were
    saved), each with `edited` (its last edit time, if any), `editable` and
    `locks_at` (the 24-hour window, from saved_at)."""
    rows = [dict(zip(ENTRY_COLUMNS, row)) for row in conn.execute(
        f"SELECT {', '.join(ENTRY_COLUMNS)} FROM notebook_entries WHERE {where}"
        " ORDER BY said_at, seq", params)]
    edited = {}
    ids = [row["id"] for row in rows]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for entry_id, last in conn.execute(
                "SELECT entry_id, MAX(edited_at) FROM notebook_entry_edits"
                f" WHERE entry_id IN ({','.join('?' * len(chunk))}) GROUP BY entry_id", chunk):
            edited[entry_id] = last
    for row in rows:
        row["edited"] = edited.get(row["id"])
        row["editable"] = not journaldb.is_locked(row["saved_at"])
        try:
            row["locks_at"] = journaldb.locks_at(row["saved_at"])
        except (TypeError, ValueError):
            row["locks_at"] = None
    return rows


def read_entry(conn, entry_id: str, live_only: bool = True) -> Optional[dict]:
    where = "id = ?" + (" AND deleted_at IS NULL" if live_only else "")
    found = fetch_entries(conn, where, (entry_id,))
    return found[0] if found else None


# --------------------------------------------------------------------------------
# record — every entry is born through here.
#
# SAVING AN ENTRY NEVER FAILS BECAUSE OF THE DATABASE. If the write can't happen
# (busy past the wait, the file broken), the entry is appended to the holding
# file and its provisional id is returned with held=True. The next successful
# write — or the reconciler's minute cron — drains it in. This is the journal's
# record/_hold/drain_holding pattern (stream.py), on its own file.
# --------------------------------------------------------------------------------

def _mint_id(said_at: str, who: str, taken) -> str:
    base = f"{said_at[:10]}.{said_at[11:13]}{said_at[14:16]}{who.lower()}"
    if not taken(base):
        return base
    counter = 2
    while taken(f"{base}{counter}"):
        counter += 1
    return f"{base}{counter}"


def _insert(conn, entry: dict, strict: bool = True) -> (str, bool):
    """Write one entry inside an open transaction. Returns (id, inserted).
    With strict=False (draining the holding file) an entry already in the
    database — same notebook, speaker, time and words — is recognized instead
    of written twice, and a reply to an entry that's gone is kept without
    its link."""
    said_at, body, who = entry["said_at"], entry["body"], entry["who"]
    fingerprint = journaldb.fingerprint(who, said_at, body)
    if not strict:
        same = conn.execute("SELECT id FROM notebook_entries WHERE notebook = ? AND fingerprint = ?",
                            (entry["notebook"], fingerprint)).fetchone()
        if same:
            return same[0], False
    if not conn.execute("SELECT 1 FROM notebooks WHERE slug = ?", (entry["notebook"],)).fetchone():
        raise NotebookError(f"no such notebook: {entry['notebook']}")
    reply_to = entry.get("reply_to")
    if reply_to and not conn.execute(
            "SELECT 1 FROM notebook_entries WHERE id = ? AND notebook = ? AND deleted_at IS NULL",
            (reply_to, entry["notebook"])).fetchone():
        if strict:
            raise NotebookError(f"no such entry to answer: {reply_to}")
        reply_to = None
    entry_id = _mint_id(said_at, who, lambda candidate: conn.execute(
        "SELECT 1 FROM notebook_entries WHERE id = ?", (candidate,)).fetchone() is not None)
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM notebook_entries").fetchone()[0]
    conn.execute(
        f"INSERT INTO notebook_entries ({', '.join(ENTRY_COLUMNS)})"
        f" VALUES ({', '.join('?' * len(ENTRY_COLUMNS))})",
        (entry_id, entry["notebook"], who, said_at, body, entry.get("label") or None, fingerprint,
         entry.get("door") or None, entry.get("session") or None, reply_to, seq,
         entry.get("saved_at") or journaldb.now_text(), None, None))
    return entry_id, True


def _write(root: Path, entry: dict, db_file: Optional[Path], strict: bool = True) -> (str, bool):
    conn = connect(_db_file(root, db_file))
    try:
        journaldb.begin_immediate(conn)
        try:
            entry_id, inserted = _insert(conn, entry, strict)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return entry_id, inserted


def held_entries(root: Path) -> List[dict]:
    """What's waiting in the holding file. Never raises."""
    try:
        # "\n" only — splitlines() would also break at the Unicode line
        # separators her words can hold, which JSON leaves raw.
        lines = holding_path(root).read_text(encoding="utf-8").split("\n")
    except OSError:
        return []
    held = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("body") and entry.get("said_at"):
            held.append(entry)
    return held


def _hold(root: Path, entry: dict, error: Exception) -> str:
    """Append an entry the database couldn't take to the holding file and
    return its provisional id — unique among held entries, so a held note
    can point at a held quote and drain re-links them. One append per line.
    If even this fails the error propagates, and the caller logs the words."""
    waiting = {held.get("provisional_id") for held in held_entries(root)}
    provisional = _mint_id(entry["said_at"], entry["who"], lambda candidate: candidate in waiting)
    line = dict(entry, held_at=journaldb.now_text(), error=repr(error), provisional_id=provisional)
    path = holding_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    return provisional


def drain(root: Path, db_file: Optional[Path] = None) -> int:
    """Move every held entry into the database, oldest first. Returns how
    many landed. An entry that still can't be written stays held. A held
    reply whose quote was held too is re-linked to the quote's final id.
    Safe to run from several processes: a lock beside the file serializes
    drains, and an entry already in the database is recognized, not doubled."""
    path = holding_path(root)
    if not path.exists() or path.stat().st_size == 0:
        return 0
    landed, renamed, touched = 0, {}, set()
    with open(path.with_suffix(".lock"), "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        remaining = []
        for raw in path.read_text(encoding="utf-8").split("\n"):
            if not raw.strip():
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                remaining.append(raw)   # unreadable: keep it for a person to look at
                continue
            if entry.get("reply_to") in renamed:
                entry["reply_to"] = renamed[entry["reply_to"]]
            try:
                entry_id, inserted = _write(root, entry, db_file, strict=False)
            except (NotebookError, *_DB_FAILURES):
                remaining.append(raw)
                continue
            if entry.get("provisional_id"):
                renamed[entry["provisional_id"]] = entry_id
            landed += inserted
            touched.add(entry["notebook"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(line + "\n" for line in remaining), encoding="utf-8")
        os.replace(tmp, path)
    for slug in touched:
        render_quietly(root, slug, db_file)
    return landed


def _drain_if_waiting(root: Path, db_file: Optional[Path]) -> None:
    try:
        path = holding_path(root)
        if path.exists() and path.stat().st_size:
            drain(root, db_file)
    except Exception:
        pass   # the minute cron tries again


def record(root: Path, notebook: str, who: str, body: str, *, said_at: Optional[str] = None,
           label: Optional[str] = None, door: Optional[str] = None, session: Optional[str] = None,
           reply_to: Optional[str] = None, saved_at: Optional[str] = None,
           db_file: Optional[Path] = None) -> dict:
    """Save one entry, word for word. Returns {"id", "held"}. `said_at`
    backdates it ('YYYY-MM-DD HH:MM:SS'); `saved_at` is only for the import
    (an imported entry is saved as of when it was said, so it locks at once).
    The words are kept exactly, except trailing newlines."""
    who = (who or "").upper()
    if who not in VALID_WHO:
        raise NotebookError(f"who must be B, K or S, got {who!r}")
    if not (body or "").strip():
        raise NotebookError("empty words — nothing saved")
    if not SLUG_RE.match(notebook or ""):
        raise NotebookError(f"no such notebook: {notebook!r}")
    said_at = said_at or journaldb.now_text()
    try:
        datetime.strptime(said_at, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise NotebookError(f"said_at must be 'YYYY-MM-DD HH:MM:SS', got {said_at!r}")
    entry = {"notebook": notebook, "who": who, "body": body.rstrip("\n"), "said_at": said_at,
             "label": label or None, "door": door or None, "session": session or None,
             "reply_to": reply_to or None, "saved_at": saved_at or None}
    # An answer to an entry that is itself still held waits with it.
    if reply_to and any(held.get("provisional_id") == reply_to for held in held_entries(root)):
        return {"id": _hold(root, entry, RuntimeError("answers a held entry")), "held": True}
    try:
        entry_id, _inserted = _write(root, entry, db_file)
    except NotebookError:
        raise
    except _DB_FAILURES as error:
        return {"id": _hold(root, entry, error), "held": True}
    render_quietly(root, notebook, db_file)
    _drain_if_waiting(root, db_file)
    return {"id": entry_id, "held": False}


# --------------------------------------------------------------------------------
# edit / delete — inside the 24 hours only.
# --------------------------------------------------------------------------------

def _locked_refusal(entry: dict, verb: str) -> NotebookError:
    return NotebookError(
        f"entry {entry['id']} is locked — it was saved more than 24 hours ago"
        f" (locked at {entry['locks_at']}), so it can't be {verb}. Add a note to it instead.")


def _change(root: Path, entry_id: str, db_file: Optional[Path], verb: str, apply) -> dict:
    """Run one in-window change: read the live entry, refuse it kindly if it
    has locked (the trigger refuses bluntly either way), apply, commit, and
    redraw the notebook's file."""
    conn = connect(_db_file(root, db_file))
    try:
        entry = read_entry(conn, entry_id)
        if entry is None:
            raise NotebookError(f"no such entry: {entry_id}")
        if not entry["editable"]:
            raise _locked_refusal(entry, verb)
        journaldb.begin_immediate(conn)
        try:
            changed = apply(conn, entry)
            conn.execute("COMMIT")
        except sqlite3.Error as error:
            conn.execute("ROLLBACK")
            if _is_lock_refusal(error):
                raise _locked_refusal(entry, verb)
            raise NotebookError(f"notebook database unavailable: {error}")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    except sqlite3.Error as error:
        raise NotebookError(f"notebook database unavailable: {error}")
    finally:
        conn.close()
    if changed:
        render_quietly(root, entry["notebook"], db_file)
    return entry


def edit(root: Path, entry_id: str, body: str, by: str = "unknown",
         db_file: Optional[Path] = None) -> dict:
    """Change an entry's words inside its 24 hours. Same words is no edit and
    leaves no trace. Returns the entry as it is now."""
    if not (body or "").strip():
        raise NotebookError("empty words — entry not edited")
    new_body = body.rstrip("\n")

    def apply(conn, entry):
        if new_body == entry["body"]:
            return False
        conn.execute("UPDATE notebook_entries SET body = ?, fingerprint = ? WHERE id = ?",
                     (new_body, journaldb.fingerprint(entry["who"], entry["said_at"], new_body),
                      entry["id"]))
        conn.execute(
            "INSERT INTO notebook_entry_edits (entry_id, edited_at, by, before, after)"
            " VALUES (?, ?, ?, ?, ?)", (entry["id"], journaldb.now_text(), by, entry["body"], new_body))
        return True

    _change(root, entry_id, db_file, "edited", apply)
    conn = connect(_db_file(root, db_file))
    try:
        return read_entry(conn, entry_id)
    finally:
        conn.close()


def delete(root: Path, entry_id: str, by: str = "unknown", db_file: Optional[Path] = None) -> None:
    """Hide an entry inside its 24 hours. The row stays, marked."""
    def apply(conn, entry):
        conn.execute("UPDATE notebook_entries SET deleted_at = ?, deleted_by = ? WHERE id = ?",
                     (journaldb.now_text(), by, entry["id"]))
        return True

    _change(root, entry_id, db_file, "deleted", apply)


def note(root: Path, on: str, body: str, door: str = "web", db_file: Optional[Path] = None) -> dict:
    """A later thought on an entry (usually a locked one): a new B entry said
    now, in the same notebook, answering it."""
    conn = connect(_db_file(root, db_file))
    try:
        target = read_entry(conn, on)
    finally:
        conn.close()
    if target is None:
        raise NotebookError(f"no such entry: {on}")
    return record(root, target["notebook"], "B", body, door=door, reply_to=on, db_file=db_file)


# --------------------------------------------------------------------------------
# render — the notebook's markdown file, redrawn from the rows.
#
# The header, then one block per entry, oldest first:
#
#     **2026-08-20 10:53** (its label, if any)
#
#     > her words, line by line
#
# A context entry (S) is shown in square brackets, inside the block before it
# when said in the same minute. A kept session reply (K) is introduced by the
# notebook's kept_intro line, and her words answering it follow under its
# kept_reply line, in the same block. A later note on an entry says which one.
# --------------------------------------------------------------------------------

def _quote(body: str) -> str:
    """Her words as a block quote: every line behind '> ', an empty line as '>'."""
    return "\n".join(f"> {line}" if line else ">" for line in body.split("\n"))


def render_text(notebook: dict, entries: List[dict]) -> str:
    live = [entry for entry in entries if not entry.get("deleted_at")]
    by_id = {entry["id"]: entry for entry in live}
    # Her words answering a kept session reply are drawn under it.
    answers: Dict[str, List[dict]] = {}
    for entry in live:
        parent = by_id.get(entry.get("reply_to"))
        if parent and parent["who"] == "K" and entry["who"] == "B":
            answers.setdefault(parent["id"], []).append(entry)
    drawn_under = {answer["id"] for group in answers.values() for answer in group}
    intro = notebook.get("kept_intro") or DEFAULT_KEPT_INTRO
    reply_line = notebook.get("kept_reply") or DEFAULT_KEPT_REPLY

    blocks: List[List[str]] = []
    last_minute = None
    for entry in live:
        if entry["id"] in drawn_under:
            continue
        minute = entry["said_at"][:16]
        if entry["who"] == "S" and blocks and minute == last_minute:
            blocks[-1].append(f"[{entry['body']}]")
            continue
        notes = []
        parent = by_id.get(entry.get("reply_to"))
        if parent:
            notes.append(f"a later note on {parent['said_at'][:16]}")
        if entry.get("label"):
            notes.append(entry["label"])
        time_line = f"**{minute}**" + "".join(f" ({text})" for text in notes)
        if entry["who"] == "S":
            parts = [time_line, f"[{entry['body']}]"]
        elif entry["who"] == "K":
            parts = [time_line, intro, _quote(entry["body"])]
            if answers.get(entry["id"]):
                parts.append(reply_line)
                parts.extend(_quote(answer["body"]) for answer in answers[entry["id"]])
        else:
            parts = [time_line, _quote(entry["body"])]
        blocks.append(parts)
        last_minute = minute
    header = (notebook.get("header") or "").strip("\n")
    sections = ([header] if header else []) + ["\n\n".join(parts) for parts in blocks]
    return "\n\n".join(sections) + "\n"


def _write_atomically(path: Path, text: str) -> bool:
    """Write the file only if its text changed — temp file beside it, fsync,
    then moved into place, so a reader sees the whole file or the old one."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True


def render(root: Path, slug: str, db_file: Optional[Path] = None) -> Path:
    conn = connect(_db_file(root, db_file))
    try:
        notebook = get_notebook(conn, slug)
        if notebook is None:
            raise NotebookError(f"no such notebook: {slug}")
        entries = fetch_entries(conn, "notebook = ? AND deleted_at IS NULL", (slug,))
    finally:
        conn.close()
    path = safe_out_path(root, notebook["out_file"])
    _write_atomically(path, render_text(notebook, entries))
    return path


def render_quietly(root: Path, slug: str, db_file: Optional[Path] = None) -> None:
    """Redraw after a write. Best-effort: the entry is already saved, so a
    failure here must not make the save look failed. The next write redraws."""
    try:
        render(root, slug, db_file)
    except Exception as error:
        print(f"notebook render failed for {slug}: {error!r}", file=sys.stderr)


# --------------------------------------------------------------------------------
# The hourly text export, and loading it back. Rule 5 of the journal's design,
# for notebooks: every word stays in git. Under `<out>/notebooks/`:
#
#   schema.sql            the CREATE statements
#   notebooks.sql         the notebooks rows, as INSERT lines
#   entries/<slug>.jsonl  one entry per line, every column, in saved order
#   edits.sql             notebook_entry_edits, as INSERT lines
#
# A file is only rewritten when its text changed. `load` only adds: notebooks,
# then entries in order (so a reply's entry is there first), then edits.
# --------------------------------------------------------------------------------

def export(conn: sqlite3.Connection, out_dir) -> Dict[str, object]:
    import journal_export
    folder = Path(out_dir) / "notebooks"
    result = {"schema": False, "notebooks": False, "entries": [], "edits": False}
    if conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN (?, ?, ?)",
                    TABLES).fetchone()[0] < len(TABLES):
        return result   # an older database with no notebooks yet
    schema = [sql for (sql,) in conn.execute(
        "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND tbl_name IN (?, ?, ?)"
        " ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END, name", TABLES)]
    result["schema"] = journal_export._write_if_changed(
        folder / "schema.sql", "".join(statement + ";\n" for statement in schema))
    result["notebooks"] = journal_export._write_if_changed(
        folder / "notebooks.sql", "".join(journal_export._insert_lines(conn, "notebooks")))
    by_notebook: Dict[str, List[str]] = {slug: [] for (slug,) in conn.execute("SELECT slug FROM notebooks")}
    for row in conn.execute(f"SELECT {', '.join(ENTRY_COLUMNS)} FROM notebook_entries ORDER BY seq"):
        record_ = dict(zip(ENTRY_COLUMNS, row))
        by_notebook.setdefault(record_["notebook"], []).append(
            json.dumps(record_, ensure_ascii=False, sort_keys=True) + "\n")
    for slug, lines in by_notebook.items():
        if journal_export._write_if_changed(folder / "entries" / f"{slug}.jsonl", "".join(lines)):
            result["entries"].append(slug)
    result["edits"] = journal_export._write_if_changed(
        folder / "edits.sql", "".join(journal_export._insert_lines(conn, "notebook_entry_edits")))
    return result


def load(conn: sqlite3.Connection, out_dir) -> Dict[str, int]:
    """Put a notebook export back into a database. Only adds; safe twice."""
    import journal_export
    folder = Path(out_dir) / "notebooks"
    counts = {"entries added": 0, "rows added": 0, "already there": 0, "fingerprint mismatches": 0}
    if not folder.is_dir():
        return counts
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for name in ("schema.sql", "notebooks.sql"):
            if (folder / name).exists():
                journal_export._run_statements(conn, (folder / name).read_text(encoding="utf-8"), counts)
        rows = []
        for path in sorted((folder / "entries").glob("*.jsonl")) if (folder / "entries").is_dir() else []:
            for line in path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    rows.append(json.loads(line))
        for row in sorted(rows, key=lambda row: row["seq"]):
            if row["fingerprint"] != journaldb.fingerprint(row["who"], row["said_at"], row["body"]):
                counts["fingerprint mismatches"] += 1
            cursor = conn.execute(
                f"INSERT OR IGNORE INTO notebook_entries ({', '.join(ENTRY_COLUMNS)})"
                f" VALUES ({', '.join('?' * len(ENTRY_COLUMNS))})", [row.get(c) for c in ENTRY_COLUMNS])
            counts["entries added" if cursor.rowcount > 0 else "already there"] += 1
        if (folder / "edits.sql").exists():
            journal_export._run_statements(conn, (folder / "edits.sql").read_text(encoding="utf-8"), counts)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return counts


# --------------------------------------------------------------------------------
# The command line: define, record, note, edit, delete, drain, render, list.
# --------------------------------------------------------------------------------

def _body(args) -> str:
    if getattr(args, "body_file", None):
        return Path(args.body_file).read_text(encoding="utf-8")
    return sys.stdin.read()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Notebooks: notes kept word for word.")
    sub = parser.add_subparsers(dest="verb", required=True)
    define_parser = sub.add_parser("define", help="make or change a notebook")
    define_parser.add_argument("slug")
    define_parser.add_argument("--name", required=True)
    define_parser.add_argument("--out", required=True, help="markdown file, relative to the vault root")
    define_parser.add_argument("--header-file")
    record_parser = sub.add_parser("record", help="save an entry (words on stdin or --body-file)")
    record_parser.add_argument("notebook")
    record_parser.add_argument("--who", default="B")
    record_parser.add_argument("--label")
    record_parser.add_argument("--door", default="cli")
    record_parser.add_argument("--session")
    record_parser.add_argument("--reply-to")
    record_parser.add_argument("--body-file")
    note_parser = sub.add_parser("note", help="a later note on an entry")
    note_parser.add_argument("on")
    note_parser.add_argument("--body-file")
    edit_parser = sub.add_parser("edit", help="change an entry's words (inside 24 hours)")
    edit_parser.add_argument("id")
    edit_parser.add_argument("--by", default="cli")
    edit_parser.add_argument("--body-file")
    delete_parser = sub.add_parser("delete", help="hide an entry (inside 24 hours)")
    delete_parser.add_argument("id")
    delete_parser.add_argument("--by", default="cli")
    sub.add_parser("drain", help="move held entries into the database")
    render_parser = sub.add_parser("render", help="redraw a notebook's file")
    render_parser.add_argument("slug")
    sub.add_parser("list", help="every notebook")
    args = parser.parse_args(argv)
    try:
        root = content_root()
        if args.verb == "define":
            header = Path(args.header_file).read_text(encoding="utf-8") if args.header_file else ""
            define(root, args.slug, args.name, args.out, header)
            print(render(root, args.slug))
        elif args.verb == "record":
            saved = record(root, args.notebook, args.who, _body(args), label=args.label,
                           door=args.door, session=args.session, reply_to=args.reply_to)
            print(saved["id"] + (" (held)" if saved["held"] else ""))
        elif args.verb == "note":
            saved = note(root, args.on, _body(args), door="cli")
            print(saved["id"] + (" (held)" if saved["held"] else ""))
        elif args.verb == "edit":
            print(edit(root, args.id, _body(args), by=args.by)["id"])
        elif args.verb == "delete":
            delete(root, args.id, by=args.by)
        elif args.verb == "drain":
            print(drain(root))
        elif args.verb == "render":
            print(render(root, args.slug))
        elif args.verb == "list":
            conn = connect(_db_file(root, None))
            try:
                for notebook in list_notebooks(conn):
                    print(f"{notebook['slug']}\t{notebook['entries']} entries\t"
                          f"last {notebook['last_said_at'] or '-'}\t{notebook['out_file']}")
            finally:
                conn.close()
    except NotebookError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
