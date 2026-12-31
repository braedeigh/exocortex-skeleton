"""The journal engine's CLI door (tools/stream/stream.py `main`).

Pins `--body-file`: a card body read from a file instead of stdin, so a gated
keeper session (tools/act_ask_gate.py refuses pipes, redirects, backticks and
literal newlines in a Bash line) can mint the day's context card as one bare
command. The body itself may carry every character the gate bans — that's the
whole point — and must land in the card byte-for-byte.
"""
import io

import pytest

from tools.stream import stream


@pytest.fixture
def stream_root(tmp_path, monkeypatch):
    """A fresh, empty vault for the engine. Root resolution is lazy (read on
    every call), so pointing the env var at tmp_path is enough."""
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(tmp_path))
    monkeypatch.setenv("TULKU_STREAM_DB", str(tmp_path / "exo.db"))
    return tmp_path


BODY = 'Day 3 | live: `todo-closer` | "quoted" > $(not run) <b>\nKeeper: Test'


def test_record_body_file_mints_card_with_gate_hostile_body(stream_root, capsys):
    body = stream_root / "ctx.md"
    body.write_text(BODY, encoding="utf-8")
    rc = stream.main(["record", "--who", "K", "--kind", "context",
                      "--ts", "2026-09-17 03:10:00", "--body-file", str(body)])
    assert rc == 0
    cid = capsys.readouterr().out.strip()
    card = stream.read_card(cid)
    assert card.kind == "context"
    assert card.body == BODY


def test_record_falls_back_to_stdin_without_body_file(stream_root, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("a plain question?"))
    rc = stream.main(["record", "--who", "K", "--ts", "2026-09-17 09:00:00"])
    assert rc == 0
    cid = capsys.readouterr().out.strip()
    assert stream.read_card(cid).body == "a plain question?"


def test_record_missing_body_file_is_an_error_not_a_card(stream_root, capsys):
    rc = stream.main(["record", "--who", "K", "--body-file", str(stream_root / "nope.md")])
    assert rc == 1
    assert "--body-file" in capsys.readouterr().err
    assert not list(stream.pool_dir().glob("*.md")) if stream.pool_dir().exists() else True


def test_edit_body_file_replaces_body(stream_root, capsys):
    body = stream_root / "one.md"
    body.write_text("first", encoding="utf-8")
    assert stream.main(["record", "--who", "B", "--ts", "2026-09-17 10:00:00",
                        "--body-file", str(body)]) == 0
    cid = capsys.readouterr().out.strip()
    body.write_text("second | `edited`", encoding="utf-8")
    assert stream.main(["edit", cid, "--body-file", str(body)]) == 0
    assert stream.read_card(cid).body == "second | `edited`"


# --- an old body file is someone else's words -------------------------------
# A failed Write leaves the previous session's file in place; the record that
# follows must refuse it rather than mint that text into today's card.

def _age(path, seconds):
    import os
    import time
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_record_refuses_a_body_file_left_by_an_earlier_session(stream_root, capsys):
    body = stream_root / "keeper-context.md"
    body.write_text("Sunday, day seventy-four. Keeper: Someone Earlier", encoding="utf-8")
    _age(body, 15 * 60)
    rc = stream.main(["record", "--who", "K", "--kind", "context",
                      "--ts", "2026-12-14 03:02:00", "--body-file", str(body)])
    assert rc == 1
    assert "Write the file again" in capsys.readouterr().err
    assert stream.load_day_cards("2026-12-14") == []
    # and edit holds the same line: a correction from an old file is refused too
    body.write_text("first", encoding="utf-8")
    assert stream.main(["record", "--who", "K", "--ts", "2026-12-14 09:00:00",
                        "--body-file", str(body)]) == 0
    cid = capsys.readouterr().out.strip()
    _age(body, 15 * 60)
    assert stream.main(["edit", cid, "--body-file", str(body)]) == 1
    assert stream.read_card(cid).body == "first"


# --- a later header can correct a locked one ---------------------------------

def _mint_context(stream_root, capsys, ts, text):
    body = stream_root / f"ctx-{ts[11:13]}{ts[14:16]}{ts[17:]}.md"
    body.write_text(text, encoding="utf-8")
    assert stream.main(["record", "--who", "K", "--kind", "context",
                        "--ts", ts, "--body-file", str(body)]) == 0
    return capsys.readouterr().out.strip()


def test_a_correcting_header_replaces_the_wrong_one_but_a_handoff_does_not(stream_root, capsys):
    wrong = _mint_context(stream_root, capsys, "2026-12-09 03:03:17", "Stale header. Keeper: Rill")
    right = _mint_context(stream_root, capsys, "2026-12-09 03:03:35", "Right header. Keeper: Shaw")
    handoff = _mint_context(stream_root, capsys, "2026-12-09 15:00:00", "Handoff. Keeper: Shaw → Next")

    # Unlinked, the first header wins, so a mid-day handoff never hides the
    # morning's (and, until it's corrected, neither does a fix minted later).
    assert "Stale header" in stream.render_day_text("2026-12-09")

    # The correction: link the right header to the wrong one as a note.
    assert stream.main(["link", right, wrong, "--kind", "note"]) == 0
    text = stream.render_day_text("2026-12-09")
    assert "Right header. Keeper: Shaw" in text
    assert "Stale header" not in text and "Handoff" not in text
    # nothing was hidden or rewritten: both cards are still in the pool
    assert {c.id for c in stream.load_day_cards("2026-12-09")} >= {wrong, right, handoff}
