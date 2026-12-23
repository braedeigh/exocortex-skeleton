"""The fairy cast: who is in it, and whether its history is counted honestly.

The page at /fairies draws each persona by when it was last called, so a wrong
count here is a drawing that lies. These tests build a small cast out of real
command files and real rows, then read it back through the route.
"""
from datetime import datetime

import pytest
from flask import Flask

import config
import sqlstore
import store
from routes import fairies

NOW = datetime(2026, 10, 23, 12, 0, 0)

PERSONA = "---\ndescription: Activate {name} — {role}\n---\n\nYou are now **{name}** — a voice.\n"


@pytest.fixture
def commands(data_dir, tmp_path, monkeypatch):
    """A commands folder holding three personas and one plain command."""
    folder = tmp_path / "commands"
    folder.mkdir()
    for key, name, role in (("ember", "Ember", "the builder"), ("the-pair", "the pair", "two voices"),
                            ("left", "Left", "one half"), ("right", "Right", "the other half")):
        (folder / f"{key}.md").write_text(PERSONA.format(name=name, role=role))
    (folder / "cleanup.md").write_text("---\ndescription: Tidy the repo\n---\n\nDelete stale branches.\n")
    monkeypatch.setattr(config, "COMMANDS_DIR", str(folder))
    return folder


def _skill(call_id, key, at, conv="c1"):
    conn = sqlstore.open_db()
    conn.execute("INSERT INTO tool_calls (tool_use_id, source, conv, at, day, hour, name, target)"
                 " VALUES (?, 'observatory', ?, ?, ?, 9, 'Skill', ?)", (call_id, conv, at, at[:10], key))
    conn.commit()
    conn.close()


def _typed(text, at, conv="c1"):
    conn = sqlstore.open_db()
    conn.execute("INSERT INTO chat_lines_fts (conv, turn, who, at, text) VALUES (?, 0, 'B', ?, ?)",
                 (conv, at, text))
    conn.commit()
    conn.close()


def _cast(monkeypatch):
    import fairycast
    real = fairycast.cast
    monkeypatch.setattr(fairycast, "cast", lambda: real(now=NOW))
    fairies._kept["answer"] = None
    app = Flask(__name__)
    fairies.register(app)
    answer = app.test_client().get("/api/fairies").get_json()
    return answer, {fairy["key"]: fairy for fairy in answer["fairies"]}


def test_only_persona_files_join_the_cast_and_an_undressed_one_is_a_plain_light(commands, monkeypatch):
    answer, cast = _cast(monkeypatch)
    assert sorted(cast) == ["ember", "left", "right", "the-pair"]
    assert cast["the-pair"]["name"] == "Pair"
    assert cast["ember"]["role"] == "the builder"
    assert cast["ember"]["form"] == "wisp" and cast["ember"]["visits"] == 0
    assert cast["ember"]["hours_ago"] is None
    assert answer["title"] == "Fairies"
    assert answer["host"]["name"] == config.APP_NAME and answer["ground"]["idle_minutes"] is None


def test_a_typed_command_and_the_call_it_sets_off_are_one_visit(commands, monkeypatch):
    _typed("/ember fix the thing", "2026-10-23T09:00:00")
    _skill("t1", "ember", "2026-10-23T09:00:20.500")
    # Later, the same day, in another conversation: a second visit.
    _skill("t2", "ember", "2026-10-23T10:00:00.000", conv="c2")
    # Not a summons: a path and a longer word that only contain the name.
    _typed("see docs/ember.md and /embers", "2026-10-23T11:00:00")
    (store.DATA_DIR / "bot_chats").mkdir()
    store.write("bot_chats/index", {"c2": {"title": "Second sitting"}})
    answer, cast = _cast(monkeypatch)
    assert cast["ember"]["visits"] == 2
    assert cast["ember"]["hours_ago"] == 2.0
    assert cast["ember"]["last_conv"] == {"id": "c2", "title": "Second sitting"}
    assert cast["ember"]["days"][-1] == 2 and sum(cast["ember"]["days"]) == 2
    # The newest tool call of any kind was two hours before "now".
    assert answer["ground"]["idle_minutes"] == 120.0
    assert answer["ring"][-1] == 2


def test_a_command_that_wakes_others_gives_them_its_visits_and_is_not_drawn(commands, monkeypatch):
    store.write("fairy_cast", {"title": "The Hollow", "fairies": {
        "the-pair": {"wakes": ["left", "right"]},
        "left": {"form": "flame", "hue": "#ffa24a", "retired": True}}})
    _skill("t1", "the-pair", "2026-10-20T09:00:00.000")
    _skill("t2", "left", "2026-09-01T09:00:00.000")
    answer, cast = _cast(monkeypatch)
    assert "the-pair" not in cast
    assert cast["left"]["visits"] == 2 and cast["right"]["visits"] == 1
    assert cast["left"]["form"] == "flame" and cast["left"]["retired"] is True
    # Three days back from today sits three beads before the last one; the
    # September visit is older than the ring and lights nothing.
    assert cast["right"]["days"][-4] == 1 and sum(cast["left"]["days"]) == 1
    assert answer["title"] == "The Hollow"


def test_the_ground_counts_only_crickets_switched_on_and_things_in_the_shed(tmp_path):
    import fairycast
    roster = tmp_path / "roster"
    roster.write_text("# id  model  state\ntodos  sonnet  on  # files to-dos\nsleep  sonnet  off  # not yet\n"
                      "                 # a wrapped comment that says on on on\nfood  sonnet  on\n")
    shed = tmp_path / "shed"
    (shed / "old-page").mkdir(parents=True)
    (shed / "README.md").write_text("what the shed is")
    assert fairycast.crickets_on(roster) == 2
    assert fairycast.shed_count(shed) == 1
    assert fairycast.crickets_on(tmp_path / "missing") == 0
