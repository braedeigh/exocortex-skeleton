"""Notebooks — the notebook page's API, and the save every notebook door uses.

A notebook keeps the owner's notes about one thing word for word, like the
journal, but in its own tables (tools/stream/notebookdb.py; the design in
docs/notebooks.md). Nothing here is ever a journal card.

  - GET  /api/notebooks              — every notebook, for the cards at the top
                                       of the Personal room: name, newest
                                       entry's time, its open chat if any
  - GET  /api/notebooks/<slug>       — the notebook and every live entry, each
                                       with its 24-hour window and, for an
                                       answer, what it answers
  - POST /api/notebooks/<slug>/add   — the quick typing box: save now, no reply
  - POST /api/notebooks/<slug>/note  — a later note on an entry
  - POST /api/notebooks/<slug>/update, /delete — inside the 24 hours only;
                                       409 with a sentence after
  - POST /api/notebooks/<slug>/talk  — the chat to talk it through in: her
                                       newest open Personal chat saving to
                                       this notebook, or a new one

`capture()` is the save the Observatory's notebook chats call
(routes/observatory.py): it never raises, and logs a failure to the same
capture-failure file the journal uses.

Touches: tools/stream/notebookdb.py (the engine), routes/observatory.py
(notebook chats, and new_session for /talk), routes/terminal.py (the failure
log), routes/cards.py (the shape this mirrors).
"""
from datetime import datetime

from flask import jsonify, request

import sqlstore
import store
from tools.stream import notebookdb

SNIPPET_WORDS = 12
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# The room a notebook lives in, and where /talk starts its chat.
NOTEBOOK_LANE = "personal"


def _root():
    """The vault's content folder, resolved fresh each call (tests move it)."""
    return store.CONTENT_DIR.resolve()


def _db_file():
    return sqlstore._db_path()


def _connect():
    return notebookdb.connect(_db_file())


def known(slug):
    """True when `slug` names a notebook. Never raises."""
    if not isinstance(slug, str) or not notebookdb.SLUG_RE.match(slug):
        return False
    try:
        conn = _connect()
        try:
            return notebookdb.get_notebook(conn, slug) is not None
        finally:
            conn.close()
    except Exception:
        return False


def name_of(slug):
    """A notebook's name, or None. Never raises."""
    try:
        conn = _connect()
        try:
            notebook = notebookdb.get_notebook(conn, slug)
        finally:
            conn.close()
    except Exception:
        return None
    return notebook["name"] if notebook else None


def capture(slug, text, who="B", session=None, reply_to=None, said_at=None, door="chat"):
    """Save one message to a notebook, word for word. Returns the entry id
    (a held entry's provisional id counts — it lands within the minute), or
    None when it couldn't be saved at all.

    Saving a message never breaks the send: every failure is caught and its
    words written to the capture-failure log (terminal._log_capture_failure),
    the same trace a failed journal capture leaves."""
    try:
        saved = notebookdb.record(_root(), slug, who, text, said_at=said_at, door=door,
                                  session=session, reply_to=reply_to, db_file=_db_file())
        return saved["id"]
    except Exception as error:
        from routes import terminal
        terminal._log_capture_failure(text, f"notebook {slug}: {error!r}")
        return None


def _snippet(body):
    words = (body or "").split()
    return " ".join(words[:SNIPPET_WORDS]) + ("…" if len(words) > SNIPPET_WORDS else "")


def _locked_sentence(locks_at):
    """"locked at 11:15 PM on Nov 15" — the same words the journal uses."""
    try:
        moment = datetime.strptime(locks_at, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return "locked"
    clock = moment.strftime("%I:%M %p").lstrip("0")
    return f"locked at {clock} on {MONTHS[moment.month - 1]} {moment.day}"


def _entry_dict(entry, by_id):
    """One entry in the API's shape. `reply_context` says what an answer
    answers: {id, said_at, who, snippet}, or None when that entry is gone."""
    target = by_id.get(entry["reply_to"]) if entry["reply_to"] else None
    return {
        "id": entry["id"], "who": entry["who"], "ts": entry["said_at"],
        "body": entry["body"], "label": entry["label"], "door": entry["door"],
        "session": entry["session"], "reply_to": entry["reply_to"],
        "reply_context": ({"id": target["id"], "ts": target["said_at"], "who": target["who"],
                           "snippet": _snippet(target["body"])} if target else None),
        "edited": entry["edited"], "editable": entry["editable"], "locks_at": entry["locks_at"],
    }


def _open_conversation(slug):
    """Her newest open Personal chat saving to this notebook, or None."""
    index = store.read("bot_chats/index", {})
    if not isinstance(index, dict):
        return None
    found = [(entry.get("last_at") or entry.get("started") or "", conv_id)
             for conv_id, entry in index.items()
             if isinstance(entry, dict) and entry.get("notebook") == slug
             and not entry.get("archived") and (entry.get("lane") or "") == NOTEBOOK_LANE]
    return max(found)[1] if found else None


def _error(error):
    """A NotebookError as a response: 404 for a missing entry or notebook,
    409 for a locked entry, 400 for anything else."""
    text = str(error)
    if text.startswith("no such"):
        return jsonify({"error": text}), 404
    return jsonify({"error": text}), 400


def _refuse_if_locked(slug, entry_id, verb):
    """The 24-hour rule, said kindly before the engine is asked: 404 for an
    entry that isn't in this notebook, 409 with a sentence for a locked one.
    None when the change may go ahead."""
    conn = _connect()
    try:
        entry = notebookdb.read_entry(conn, entry_id)
    finally:
        conn.close()
    if entry is None or entry["notebook"] != slug:
        return jsonify({"error": f"no such entry: {entry_id}"}), 404
    if entry["editable"]:
        return None
    return jsonify({
        "error": f"This entry {_locked_sentence(entry['locks_at'])}, so it can't be {verb}"
                 " any more. Add a note to it instead.",
        "locked": True, "locks_at": entry["locks_at"],
    }), 409


def _saved_response(slug, saved):
    """The entry just saved, read back — or {id, held: true} when it went to
    the holding file (the database was busy) and lands within the minute."""
    if saved["held"]:
        return jsonify({"id": saved["id"], "held": True})
    conn = _connect()
    try:
        entries = notebookdb.fetch_entries(conn, "notebook = ? AND deleted_at IS NULL", (slug,))
    finally:
        conn.close()
    by_id = {entry["id"]: entry for entry in entries}
    return jsonify(_entry_dict(by_id[saved["id"]], by_id))


def register(app):

    @app.route("/api/notebooks")
    def notebooks_list():
        conn = _connect()
        try:
            notebooks = notebookdb.list_notebooks(conn)
        finally:
            conn.close()
        return jsonify({"notebooks": [
            {"slug": n["slug"], "name": n["name"], "last_said_at": n["last_said_at"],
             "entries": n["entries"], "conversation": _open_conversation(n["slug"])}
            for n in notebooks]})

    @app.route("/api/notebooks/<slug>")
    def notebook_get(slug):
        conn = _connect()
        try:
            notebook = notebookdb.get_notebook(conn, slug) if notebookdb.SLUG_RE.match(slug) else None
            if notebook is None:
                return jsonify({"error": "no such notebook"}), 404
            entries = notebookdb.fetch_entries(conn, "notebook = ? AND deleted_at IS NULL", (slug,))
        finally:
            conn.close()
        by_id = {entry["id"]: entry for entry in entries}
        return jsonify({
            "notebook": {"slug": slug, "name": notebook["name"], "file": notebook["out_file"],
                         "conversation": _open_conversation(slug)},
            "entries": [_entry_dict(entry, by_id) for entry in entries],
        })

    @app.route("/api/notebooks/<slug>/add", methods=["POST"])
    def notebook_add(slug):
        body = (request.json or {}).get("body")
        if not isinstance(body, str) or not body.strip():
            return jsonify({"error": "body cannot be empty"}), 400
        if not known(slug):
            return jsonify({"error": "no such notebook"}), 404
        try:
            saved = notebookdb.record(_root(), slug, "B", body, door="web", db_file=_db_file())
        except notebookdb.NotebookError as error:
            return _error(error)
        return _saved_response(slug, saved)

    @app.route("/api/notebooks/<slug>/note", methods=["POST"])
    def notebook_note(slug):
        data = request.json or {}
        on, body = data.get("on"), data.get("body")
        if not isinstance(on, str) or not notebookdb.ENTRY_ID_RE.match(on):
            return jsonify({"error": "invalid entry id"}), 400
        if not isinstance(body, str) or not body.strip():
            return jsonify({"error": "body cannot be empty"}), 400
        conn = _connect()
        try:
            target = notebookdb.read_entry(conn, on)
        finally:
            conn.close()
        if target is None or target["notebook"] != slug:
            return jsonify({"error": f"no such entry: {on}"}), 404
        try:
            saved = notebookdb.note(_root(), on, body, door="web", db_file=_db_file())
        except notebookdb.NotebookError as error:
            return _error(error)
        return _saved_response(slug, saved)

    @app.route("/api/notebooks/<slug>/update", methods=["POST"])
    def notebook_update(slug):
        data = request.json or {}
        entry_id, body = data.get("id"), data.get("body")
        if not isinstance(entry_id, str) or not notebookdb.ENTRY_ID_RE.match(entry_id):
            return jsonify({"error": "invalid entry id"}), 400
        if not isinstance(body, str) or not body.strip():
            return jsonify({"error": "body cannot be empty"}), 400
        refused = _refuse_if_locked(slug, entry_id, "edited")
        if refused:
            return refused
        try:
            notebookdb.edit(_root(), entry_id, body, by="notebook-page", db_file=_db_file())
        except notebookdb.NotebookError as error:
            if "locked" in str(error):
                return jsonify({"error": str(error), "locked": True}), 409
            return _error(error)
        return _saved_response(slug, {"id": entry_id, "held": False})

    @app.route("/api/notebooks/<slug>/delete", methods=["POST"])
    def notebook_delete(slug):
        entry_id = (request.json or {}).get("id")
        if not isinstance(entry_id, str) or not notebookdb.ENTRY_ID_RE.match(entry_id):
            return jsonify({"error": "invalid entry id"}), 400
        refused = _refuse_if_locked(slug, entry_id, "deleted")
        if refused:
            return refused
        try:
            notebookdb.delete(_root(), entry_id, by="notebook-page", db_file=_db_file())
        except notebookdb.NotebookError as error:
            if "locked" in str(error):
                return jsonify({"error": str(error), "locked": True}), 409
            return _error(error)
        return jsonify({"ok": True})

    @app.route("/api/notebooks/<slug>/talk", methods=["POST"])
    def notebook_talk(slug):
        """The chat to talk this notebook through in. Her newest open
        Personal chat with the notebook switch on for it, or a new one made
        there (titled with the notebook's name). Returns {conversation,
        created}."""
        name = name_of(slug) if notebookdb.SLUG_RE.match(slug) else None
        if name is None:
            return jsonify({"error": "no such notebook"}), 404
        existing = _open_conversation(slug)
        if existing:
            return jsonify({"conversation": existing, "created": False})
        from routes import observatory
        conv_id = observatory.new_session(name, NOTEBOOK_LANE, notebook=slug)
        return jsonify({"conversation": conv_id, "created": True})
