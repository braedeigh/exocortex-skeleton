"""Notebooks (tools/stream/notebookdb.py, docs/notebooks.md): notes kept word
for word in their own tables, drawn into a markdown file in the vault.

What must hold: entries land in the notebook's file in the layout the file
has always had; the 24-hour rule holds in the database itself, not just in
the engine; a busy database never loses an entry and never doubles one; the
hourly export loads back identical; and a notebook can't write outside the
vault.
"""
import sqlite3

import pytest

import sqlstore
import store
from tools.stream import notebookdb

journaldb = notebookdb.journaldb

HEADER = "# Book — working notes\n\nHer words, oldest first.\n\n---"


@pytest.fixture
def root(data_dir):
    """The vault's content folder inside the test's own folder, with one notebook."""
    content = data_dir / "tulku"
    content.mkdir()
    notebookdb.define(content, "book", "Book notes", "writing/book/notes.md", HEADER,
                      kept_intro="[A session's words:]", kept_reply="[Hers:]")
    return content


def _db():
    return sqlite3.connect(store.DATA_DIR / "exo.db", isolation_level=None)


def test_entries_render_into_the_notebook_file_in_its_layout(root):
    first = notebookdb.record(root, "book", "B", "the rain stops\n\nand she wonders why",
                              said_at="2026-08-20 11:48:00")["id"]
    notebookdb.record(root, "book", "S", "This was after the council scene.",
                      said_at="2026-08-20 11:48:30")
    quote = notebookdb.record(root, "book", "K", "the knife exists in the drawer",
                              said_at="2026-08-20 11:57:00", door="highlight")["id"]
    notebookdb.record(root, "book", "B", "add this  too ", said_at="2026-08-20 11:57:10",
                      reply_to=quote)
    notebookdb.record(root, "book", "B", "Augmo necklace", said_at="2026-11-15 10:59:00",
                      label="correcting above")
    notebookdb.record(root, "book", "B", "she keeps it secret", said_at="2026-12-02 08:43:00",
                      reply_to=first)

    text = (root.parent / "writing" / "book" / "notes.md").read_text(encoding="utf-8")
    assert text == (
        HEADER + "\n\n"
        "**2026-08-20 11:48**\n\n> the rain stops\n>\n> and she wonders why\n\n"
        "[This was after the council scene.]\n\n"
        "**2026-08-20 11:57**\n\n[A session's words:]\n\n> the knife exists in the drawer\n\n"
        "[Hers:]\n\n> add this  too \n\n"
        "**2026-11-15 10:59** (correcting above)\n\n> Augmo necklace\n\n"
        "**2026-12-02 08:43** (a later note on 2026-08-20 11:48)\n\n> she keeps it secret\n"
    )


def test_the_24_hour_rule_holds_in_the_database(root):
    old = notebookdb.record(root, "book", "B", "old words", said_at="2026-08-20 09:50:00",
                            saved_at="2026-08-20 09:50:00")["id"]
    fresh = notebookdb.record(root, "book", "B", "new wrds")["id"]

    # The engine refuses kindly, and points at a note instead.
    with pytest.raises(notebookdb.NotebookError, match="locked.*Add a note"):
        notebookdb.edit(root, old, "rewritten")
    with pytest.raises(notebookdb.NotebookError, match="locked"):
        notebookdb.delete(root, old)
    # Going around the engine, the triggers refuse the same changes.
    conn = _db()
    for statement in ("UPDATE notebook_entries SET body = 'x' WHERE id = ?",
                      "UPDATE notebook_entries SET deleted_at = '2026-12-01 00:00:00' WHERE id = ?",
                      "DELETE FROM notebook_entries WHERE id = ?"):
        with pytest.raises(sqlite3.IntegrityError, match="locked"):
            conn.execute(statement, (old,))
    # Nor can the lock's own clock be moved to reopen the window, on any entry.
    with pytest.raises(sqlite3.IntegrityError, match="saved_at never changes"):
        conn.execute("UPDATE notebook_entries SET saved_at = datetime('now', 'localtime') WHERE id = ?",
                     (old,))

    # Inside the window, an edit lands and leaves its before/after behind.
    assert notebookdb.edit(root, fresh, "new words", by="test")["body"] == "new words"
    assert conn.execute("SELECT before, after FROM notebook_entry_edits WHERE entry_id = ?",
                        (fresh,)).fetchall() == [("new wrds", "new words")]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM notebook_entry_edits")
    assert conn.execute("SELECT body FROM notebook_entries WHERE id = ?", (old,)).fetchone() == ("old words",)
    notebookdb.delete(root, fresh, by="test")
    assert "new words" not in (root.parent / "writing/book/notes.md").read_text(encoding="utf-8")


def test_a_busy_database_holds_entries_and_drain_brings_them_in_once(root, monkeypatch):
    real_connect = notebookdb.connect

    def busy(path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(notebookdb, "connect", busy)
    quote = notebookdb.record(root, "book", "K", "a kept reply", said_at="2026-12-02 22:00:00")
    answer = notebookdb.record(root, "book", "B", "yes, that", said_at="2026-12-02 22:00:05",
                               reply_to=quote["id"])
    assert quote["held"] and answer["held"]
    assert len(notebookdb.held_entries(root)) == 2

    monkeypatch.setattr(notebookdb, "connect", real_connect)
    assert notebookdb.drain(root) == 2
    assert notebookdb.drain(root) == 0
    assert notebookdb.holding_path(root).read_text(encoding="utf-8") == ""
    rows = _db().execute("SELECT id, who, body, reply_to FROM notebook_entries ORDER BY seq").fetchall()
    assert [(who, body) for _, who, body, _ in rows] == [("K", "a kept reply"), ("B", "yes, that")]
    assert rows[1][3] == rows[0][0]   # the answer is re-linked to the quote's final id
    assert "[Hers:]\n\n> yes, that" in (root.parent / "writing/book/notes.md").read_text()


def test_the_same_held_entry_twice_lands_once(root, monkeypatch):
    real_connect = notebookdb.connect
    monkeypatch.setattr(notebookdb, "connect",
                        lambda path: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    notebookdb.record(root, "book", "B", "said once", said_at="2026-12-02 22:10:00")
    path = notebookdb.holding_path(root)
    path.write_text(path.read_text() * 2)   # a retry that appended it again
    monkeypatch.setattr(notebookdb, "connect", real_connect)
    assert notebookdb.drain(root) == 1
    assert _db().execute("SELECT COUNT(*) FROM notebook_entries").fetchone() == (1,)


def test_export_then_load_rebuilds_the_notebooks_exactly(root, tmp_path, monkeypatch):
    quote = notebookdb.record(root, "book", "K", "kept line", said_at="2026-08-20 10:57:00",
                              saved_at="2026-08-20 10:57:00")["id"]
    notebookdb.record(root, "book", "B", "wow", said_at="2026-08-20 10:57:00",
                      saved_at="2026-08-20 10:57:00", reply_to=quote)
    fresh = notebookdb.record(root, "book", "B", "draft")["id"]
    notebookdb.edit(root, fresh, "drafted")
    gone = notebookdb.record(root, "book", "B", "oops")["id"]
    notebookdb.delete(root, gone)

    source = sqlstore.open_db()
    out = tmp_path / "backup"
    notebookdb.export(source, out)
    assert notebookdb.export(source, out)["entries"] == []   # an idle hour rewrites nothing

    monkeypatch.setattr(store, "DATA_DIR", tmp_path / "restored")
    (tmp_path / "restored").mkdir()
    sqlstore.open_db().close()
    target = sqlite3.connect(tmp_path / "restored" / "exo.db")
    counts = notebookdb.load(target, out)
    assert counts["entries added"] == 4 and counts["fingerprint mismatches"] == 0

    def tables(conn):
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in notebookdb.TABLES}

    assert tables(target) == tables(source)
    again = notebookdb.load(target, out)
    assert again["entries added"] == 0 and again["rows added"] == 0


def test_a_notebook_file_cannot_escape_the_vault(root):
    for path in ("../outside.md", "/etc/notes.md", "", "writing/../../x.md"):
        with pytest.raises(notebookdb.NotebookError, match="outside the vault"):
            notebookdb.define(root, "bad", "Bad", path)
