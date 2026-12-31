"""Go on her word (routes/spinoff.py go_by_word, scripts/plan_go.py).

She tells a helper "make that one go" and the helper presses the session's Go
button for her. These run a real planning session to its build card (as
test_spinoff_routes.py does), then have a helper press it through the script
door, and check the result is exactly her tap's: the builder starts, the
planner closes, and her words are on the record in the planner's chat.
"""
import json

import briefstore
import store
from routes import observatory, spinoff
from scripts import plan_go
from tests.test_spinoff_routes import (  # noqa: F401  (spinoff_client is a fixture)
    _index, _offer_from, _planned, spinoff_client)

HELPER = "2026-09-27.213703"


def _helper(role="room_helper"):
    with store.mutate("bot_chats/index", {}) as index:
        index[HELPER] = {"title": "Room helper", "role": role, "lane": "coding"}


def _build_card(monkeypatch, planner, slug="pond-colour"):
    """The planner saves the agreed plan and puts up its build Go card."""
    monkeypatch.setenv("EXOCORTEX_CONV_ID", planner)
    briefstore.save(slug, "# Spinoff: paint the pond\n\n## The approved plan\nBlue.\n",
                    written_by=planner)
    assert spinoff.offer_spinoff(planner, [slug])[1] == 200
    monkeypatch.delenv("EXOCORTEX_CONV_ID")


def _press(monkeypatch, caller, *arguments):
    monkeypatch.setenv("EXOCORTEX_CONV_ID", caller)
    code = plan_go.main(list(arguments))
    monkeypatch.delenv("EXOCORTEX_CONV_ID")
    return code


def test_a_helper_pressing_go_on_her_word_starts_the_builder_and_closes_the_planner(
        spinoff_client, monkeypatch):
    planner = _planned(spinoff_client, monkeypatch)
    _build_card(monkeypatch, planner)
    _helper()
    assert _press(monkeypatch, HELPER, planner, "--owner-said", "make the pond one go") == 0
    index = _index()
    builders = [cid for cid, entry in index.items() if entry.get("planned_in") == planner]
    assert len(builders) == 1 and index[builders[0]]["spinoff_stage"] == "build"
    assert index[planner].get("archived") and "spinoff_offer" not in index[planner]
    # Her words, and who pressed it, are in the planner's chat.
    lines = [json.loads(line) for line in
             (store.DATA_DIR / "bot_chats" / f"{planner}.jsonl").read_text().splitlines()]
    pressed = [line for line in lines if line.get("type") == "go-by-word"]
    assert pressed == [{"type": "go-by-word", "words": "make the pond one go",
                        "by": HELPER, "by_title": "Room helper", "ts": pressed[0]["ts"]}]


def test_only_a_helper_with_her_words_can_press_a_card_that_is_up(spinoff_client, monkeypatch):
    planner = _planned(spinoff_client, monkeypatch)
    worker = _index()[planner]["spawned_from"]   # an ordinary session
    # Not a helper: refused, card still up.
    _build_card(monkeypatch, planner)
    assert _press(monkeypatch, worker, planner, "--owner-said", "go") == 1
    assert "spinoff_offer" in _index()[planner]
    # A helper, but no words: refused before anything is read.
    _helper("swarm_helper")
    assert _press(monkeypatch, HELPER, planner, "--owner-said", "  ") == 2
    assert _press(monkeypatch, HELPER, planner) == 2
    assert spinoff.go_by_word(planner, HELPER, "")[1] == 400
    assert "spinoff_offer" in _index()[planner] and not _index()[planner].get("archived")
    # A session with no card up: refused, and nothing written to its chat.
    observatory._chats_dir()
    other = worker
    assert spinoff.go_by_word(other, HELPER, "make it go")[1] == 409
    log = store.DATA_DIR / "bot_chats" / f"{other}.jsonl"
    assert not log.exists() or "go-by-word" not in log.read_text()


# --- The model a Go runs on ---------------------------------------------------
# A helper may name the model (`--model fable`); a bad name leaves her card
# alone; without one the builder runs on its planner's model. These planners
# are in the Coding room, where Spark works: work born in the Personal room
# keeps its parent's model whatever is named (open_spinoff's engine routing).

def _coding_planner(spinoff_client, monkeypatch, slug="pond-colour"):
    sender = _offer_from(monkeypatch, slug, lane="coding")
    body = spinoff_client.post(f"/api/spinoff/offer/{sender}/go").get_json()
    return body["spawned"][0]["conversation_id"]


def _builder(planner):
    index = _index()
    [builder] = [entry for entry in index.values() if entry.get("planned_in") == planner]
    return builder


def test_a_go_on_her_word_can_name_the_model_the_builder_runs_on(spinoff_client, monkeypatch):
    planner = _coding_planner(spinoff_client, monkeypatch)
    _build_card(monkeypatch, planner)
    _helper()
    assert _press(monkeypatch, HELPER, planner, "--owner-said", "run it on Fable",
                  "--model", "fable") == 0
    assert _builder(planner)["model"] == "fable"
    assert _index()[planner].get("archived")


def test_an_unknown_model_leaves_the_card_up_and_nothing_on_the_record(spinoff_client, monkeypatch):
    planner = _coding_planner(spinoff_client, monkeypatch)
    _build_card(monkeypatch, planner)
    _helper()
    assert _press(monkeypatch, HELPER, planner, "--owner-said", "go", "--model", "gpt") == 1
    entry = _index()[planner]
    assert "spinoff_offer" in entry and not entry.get("archived")
    assert not any(e.get("planned_in") == planner for e in _index().values())
    log = store.DATA_DIR / "bot_chats" / f"{planner}.jsonl"
    assert not log.exists() or "go-by-word" not in log.read_text()


def test_a_builder_runs_on_its_planners_model_unless_it_had_none(spinoff_client, monkeypatch):
    for slug, pinned in (("pond-colour", "fable"), ("pond-depth", None)):
        planner = _coding_planner(spinoff_client, monkeypatch, slug=slug)
        if pinned:
            with store.mutate("bot_chats/index", {}) as index:
                index[planner]["model"] = pinned
        _build_card(monkeypatch, planner, slug=slug)
        _helper()
        assert _press(monkeypatch, HELPER, planner, "--owner-said", "make it go") == 0
        builder = _builder(planner)
        assert builder.get("model") == pinned
        if pinned is None:
            assert "model" not in builder
