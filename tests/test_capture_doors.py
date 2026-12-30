"""The two doors that mint the owner's messages never mint the same one twice.

A message she sends from the web app reaches the journal through two doors:
the server (`routes/terminal.py` `_capture_journal`) and the vault's
UserPromptSubmit hook (`tools/stream/keeper_capture.py`). Either can be first.
These tests run both doors for real against one small journal — the real
engine, a real exo.db in a temp folder — and count the cards.
"""
import importlib.util
import io
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

import store
from routes import terminal

_TOOLS = Path(__file__).resolve().parents[1] / "tools" / "stream"


@pytest.fixture
def doors(data_dir, tmp_path, monkeypatch):
    """A temp journal, and the hook loaded and armed as a Keeper session."""
    data, content = tmp_path / "data", tmp_path / "content"
    data.mkdir()
    content.mkdir()
    monkeypatch.setattr(store, "DATA_DIR", data)
    monkeypatch.setattr(store, "CONTENT_DIR", content)
    monkeypatch.setenv("TULKU_STREAM_ROOT", str(content))
    monkeypatch.setenv("TULKU_STREAM_DB", str(data / "exo.db"))
    import sqlstore
    sqlstore._connect().close()
    monkeypatch.syspath_prepend(str(_TOOLS))
    spec = importlib.util.spec_from_file_location("keeper_capture_under_test", _TOOLS / "keeper_capture.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    monkeypatch.setattr(hook, "_session_mode", lambda sid, path: ("keeper", None))

    def through_hook(text):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
            {"prompt": text, "session_id": "s", "transcript_path": ""})))
        assert hook.main() == 0

    def through_server(text):
        return terminal._capture_journal(text, text)

    def cards():
        with closing(sqlite3.connect(data / "exo.db")) as conn:
            return [row[0] for row in conn.execute(
                "SELECT body FROM cards WHERE who = 'B' AND deleted_at IS NULL ORDER BY id")]

    return through_hook, through_server, cards


def test_one_message_through_both_doors_is_one_card_whichever_door_is_first(doors):
    through_hook, through_server, cards = doors
    through_hook("the hook saw this first")          # a message read mid-turn
    assert through_server("the hook saw this first")  # truthy: the server reports it journaled
    through_server("the server saw this first")       # an ordinary send
    through_hook("the server saw this first")
    assert cards() == ["the hook saw this first", "the server saw this first"]


def test_the_same_words_sent_twice_on_purpose_are_two_cards(doors):
    through_hook, through_server, cards = doors
    for _ in range(2):
        through_hook("again")
        through_server("again")
    assert cards() == ["again", "again"]


def test_a_message_only_one_door_saw_is_still_minted(doors):
    through_hook, through_server, cards = doors
    through_hook("typed straight into a terminal")
    through_server("sent while the hook was dead")
    assert cards() == ["typed straight into a terminal", "sent while the hook was dead"]


def test_machine_text_is_not_saved_as_her_words_but_a_command_with_words_is(doors):
    """The nightly /endsession, a subagent's hand-back and a carried-over
    session summary all arrive on the prompt channel. None is hers. A slash
    command she follows with words is."""
    through_hook, _through_server, cards = doors
    through_hook("/endsession")
    through_hook('<agent-message from="abc"> [Subagent hand-back] The report follows')
    through_hook("This session is being continued from a previous conversation that ran out of context.")
    through_hook("/tiller please tell me what to do")
    assert cards() == ["/tiller please tell me what to do"]
