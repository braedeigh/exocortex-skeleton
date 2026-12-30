"""Spark (spark_session.py): the one persistent chat the owner talks to about
the build, which passes her words on and never builds.

What these pin, the way Spark is really used: there is one Spark, made on
first need, and it is a helper — its turns start from a seed and carry the
lookups-only gate. Its seed is Spark's own job plus its memory of the build:
the sessions waiting on her with their questions and options, what Spark
handed on and where each of those sessions stands now, the live build log
and the projects. A turn she starts in it runs as a helper turn. Through the
gate it can file in the build log and message a session, and still can't
edit a file. Its messages glue no swarm together.
"""
import json

import pytest

import buildlog
import helper_chat
import peermail
import spark_session
import store
import swarm_helper
import swarms
import tools.helper_gate as gate
from routes import observatory

A, B, C = "2026-12-30.100000", "2026-12-30.110000", "2026-12-30.120000"


def _seed(*conv_ids, **fields):
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    with store.mutate("bot_chats/index", {}) as index:
        for conv_id in conv_ids:
            index[conv_id] = {"title": f"title {conv_id}", "lane": "coding",
                              "cwd": str(store.BUILD_DIR), **fields}


def _entry(conv_id):
    return store.read("bot_chats/index", {}).get(conv_id)


@pytest.fixture
def spark(data_dir, monkeypatch, tmp_path):
    """Spark's chat, with turns started but never run. Returns (Spark's id,
    the turns started)."""
    started = []
    monkeypatch.setattr(swarm_helper, "_spawn", lambda *a, **k: True)
    monkeypatch.setattr(observatory, "_mem_available_mb", lambda: None)
    monkeypatch.setattr(observatory, "_spawn_host",
                        lambda config, text, resume_sid, conv_id, log_path:
                        started.append((conv_id, text, config)) or True)
    repo = tmp_path / "checkout"
    repo.mkdir()
    monkeypatch.setattr(helper_chat, "_REPO", repo)
    (store.DATA_DIR / "bot_chats").mkdir(parents=True, exist_ok=True)
    return spark_session.ensure_helper(), started


def test_there_is_one_spark_and_asking_again_finds_the_same_one(spark):
    conv_id, _ = spark
    assert spark_session.spark_conversation() == conv_id
    assert spark_session.ensure_helper() == conv_id
    entry = _entry(conv_id)
    assert entry["role"] in swarms.HELPER_ROLES and entry["lane"] == "coding"
    # Closed, it is made again rather than found: a closed chat is not the door.
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id]["archived"] = "2026-12-31T00:00:00"
    assert spark_session.spark_conversation() != conv_id


def test_sparks_seed_holds_who_is_waiting_on_her_with_their_questions_and_options(spark):
    conv_id, _ = spark
    _seed(A, awaiting_questions=["Which colour for the pond?", "Ship today?"],
          awaiting_about="The pond page is built and needs two choices.",
          awaiting_options=[[{"label": "Blue", "detail": "calm"}, {"label": "Green"}], []],
          last_at="2026-12-30T10:00:00")
    _seed(B, last_at="2026-12-30T11:00:00")                       # working, asked nothing
    _seed(C, lane="personal", awaiting_questions=["A private thing?"])   # another room

    seed = helper_chat.seed_text(conv_id, _entry(conv_id))
    waiting = seed.split("# Waiting on her")[1].split("\n# ")[0]

    assert f"title {A}" in waiting and A in waiting
    assert "The pond page is built and needs two choices." in waiting
    assert "1. Which colour for the pond?" in waiting and "2. Ship today?" in waiting
    assert "- Blue" in waiting and "- Green" in waiting
    assert B not in waiting
    assert "A private thing?" not in seed


def test_sparks_seed_remembers_what_it_handed_on_and_where_each_stands(spark):
    conv_id, _ = spark
    _seed(A, B)
    observatory.peer_send(conv_id, A, 'From the owner, her words: "make the pond blue"')
    _seed(C, spawned_from=conv_id, started="2026-12-30T12:00:00", running=True)
    with store.mutate("bot_chats/index", {}) as index:
        index[A]["archived"] = "2026-12-30T13:00:00"
        index[C]["started"] = spark_session._now()

    seed = helper_chat.seed_text(conv_id, _entry(conv_id))
    handed = seed.split("# What you handed on lately")[1].split("\n# ")[0]

    assert f"passed on → title {A} ({A}, closed)" in handed
    assert "make the pond blue" in handed
    assert f"started → title {C} ({C}, working)" in handed
    assert B not in handed


def test_sparks_seed_carries_its_job_the_live_build_log_and_the_projects(spark):
    conv_id, _ = spark
    buildlog.add("A pond colour picker", by="hers", body="pick the colour")
    shipped = buildlog.add("An old shipped thing", by="hers")
    buildlog.set_status(shipped["id"], "shipped", by="spark", why="abc1234")

    seed = helper_chat.seed_text(conv_id, _entry(conv_id))

    assert "You are Spark" in seed and "you do not build" in seed
    assert "ROOM helper" not in seed and "place agents in swarms" not in seed
    log = seed.split("# The build log")[1].split("\n# ")[0]
    assert "A pond colour picker" in log and "An old shipped thing" not in log
    projects = seed.split("# The projects")[1].split("\n# ")[0]
    assert "**journal**" in projects and "**observatory**" in projects
    # Her rules file is Spark's own, not a room's.
    assert helper_chat.rules_path(_entry(conv_id)).name == "spark.md"


def test_a_turn_she_starts_in_spark_runs_as_a_helper_turn_from_the_seed(spark):
    conv_id, started = spark
    _seed(A, awaiting_questions=["Which colour for the pond?"])

    result = observatory.begin_turn(conv_id, "what's waiting on me?")

    assert result["ok"]
    [(to, text, config)] = started
    assert to == conv_id and "what's waiting on me?" in text
    assert config["helper_gate"] is True
    handed = open(config["system_prompt_file"], encoding="utf-8").read()
    assert "You are Spark" in handed and "Which colour for the pond?" in handed


@pytest.mark.parametrize("command", [
    './venv/bin/python3 scripts/build_log.py add --title "Pond colours" --by spark --body "her idea"',
    "./venv/bin/python3 scripts/build_log.py list --search pond",
    "./venv/bin/python3 scripts/peers.py send 2026-12-30.100000 \"From the owner, verbatim: 'blue'\"",
])
def test_spark_can_file_in_the_build_log_and_pass_her_words_on(command):
    assert gate.classify_tool("Bash", {"command": command}) == ("allow", None)


@pytest.mark.parametrize("command", [
    "./venv/bin/python3 scripts/build_log.py list > notes.txt",
    "sed -i s/red/blue/ pond.py",
    "git commit -am pond",
    "sudo systemctl reload exocortex.service",
])
def test_spark_still_cannot_build(command):
    assert gate.classify_tool("Bash", {"command": command})[0] == "deny"


def test_sparks_messages_glue_no_swarm_together(spark):
    conv_id, _ = spark
    _seed(A, B)
    for target in (A, B):
        observatory.peer_send(conv_id, target, "her words, passed on")
        peermail.send(conv_id, "ok", from_conv=target)
        observatory.peer_send(conv_id, target, "and one more")
    assert not swarms.sync()
    assert swarms.swarm_of(A) is None and swarms.swarm_of(B) is None


# --- What reaches Spark between resets, and how often ---------------------------------

def _grown(conv_id, minutes_ago=0):
    """Spark's chat as it stands just after a reset `minutes_ago` minutes back:
    its seed written, and the reset's time on its entry."""
    from datetime import datetime, timedelta
    helper_chat.write_seed(conv_id, _entry(conv_id))
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id]["helper_grown_at"] = (
            datetime.now() - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
    return _entry(conv_id)


def test_between_resets_the_long_lists_are_not_sent_again_however_much_they_change(spark):
    conv_id, _ = spark
    _seed(A)
    entry = _grown(conv_id, minutes_ago=5)

    buildlog.add("A brand new idea", by="hers")
    with store.mutate("bot_chats/index", {}) as index:
        index[A]["awaiting_questions"] = ["Which colour for the pond?"]
    observatory.peer_send(conv_id, A, "her words, passed on")
    update = helper_chat.write_update(conv_id, entry)

    for heading in ("# The build log", "# Waiting on her", "# What you handed on lately",
                    "# The projects", "# The build, in flight"):
        assert heading not in update
    assert "A brand new idea" not in update and "Which colour" not in update
    # It is all still one command away, as it stands now.
    assert "Which colour for the pond?" in spark_session.brief(conv_id, "waiting")
    assert "her words, passed on" in spark_session.brief(conv_id, "handed")
    # And a reset hands the long lists over fresh.
    assert "A brand new idea" in helper_chat.seed_text(conv_id, _entry(conv_id))


def test_the_tracker_is_handed_over_again_only_once_in_a_while(spark, monkeypatch):
    import config
    conv_id, _ = spark
    _seed(A)
    monkeypatch.setattr(config, "SPARK_TRACKER_MINUTES", 30)
    entry = _grown(conv_id, minutes_ago=45)       # long enough since the reset
    with store.mutate("bot_chats/index", {}) as index:
        index[A]["awaiting_questions"] = ["Which colour for the pond?"]

    # Nothing is building, so it waits however long it has been.
    assert "# The build, in flight" not in helper_chat.write_update(conv_id, entry)
    _seed(C, running=True)                        # a session starts working

    first = helper_chat.write_update(conv_id, entry)
    assert "# The build, in flight" in first and f"Waiting on her (1): title {A}" in first

    # It changes again a moment later: held back, because one was just sent.
    _seed(B, awaiting_questions=["Ship today?"])
    second = helper_chat.write_update(conv_id, entry)
    assert "# The build, in flight" not in second

    # Half an hour on, the newest picture goes out, once.
    shown = helper_chat._shown_path(conv_id)
    kept = json.loads(shown.read_text(encoding="utf-8"))
    kept["sent_at"]["tracker"] = "2026-01-01T00:00:00"
    shown.write_text(json.dumps(kept), encoding="utf-8")
    third = helper_chat.write_update(conv_id, entry)
    assert "Waiting on her (2)" in third
    assert "# The build, in flight" not in helper_chat.write_update(conv_id, entry)


def test_sparks_view_of_a_session_is_its_summary_and_project_with_no_file_lists(spark):
    import projectlink
    conv_id, _ = spark
    _seed(A, last_at="2026-12-30T10:00:00")
    projectlink.assign(f"session:{A}", ["journal"])

    seed = helper_chat.seed_text(conv_id, _entry(conv_id))
    entry = seed.split(f"## `{A}`")[1].split("\n## `")[0]

    assert "Project: journal" in entry
    assert "Edited" not in entry and "Read" not in entry
    assert "journal" in seed.split("# The build, in flight")[1].split("\n# ")[0]


def test_spark_starts_over_at_its_own_size_not_the_other_helpers(spark, monkeypatch):
    import config
    conv_id, _ = spark
    monkeypatch.setattr(config, "SPARK_RESET_TOKENS", 150_000)
    monkeypatch.setattr(config, "HELPER_RESET_TOKENS", 300_000)
    _grown(conv_id)
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id].update(claude_session_id="sid", context_tokens=140_000)
    assert helper_chat.resumes(conv_id, _entry(conv_id)) is True
    with store.mutate("bot_chats/index", {}) as index:
        index[conv_id]["context_tokens"] = 160_000
    assert helper_chat.resumes(conv_id, _entry(conv_id)) is False
    # Another helper at the same size carries on.
    assert helper_chat.resumes(conv_id, dict(_entry(conv_id), role="room_helper")) is True


def test_sparks_seed_also_lists_sudo_file_and_approval_waits_in_its_room(spark, monkeypatch):
    """She can hear through Spark that a session wants her password or a
    command approved, though she answers those on their own cards."""
    import sudo_requests
    conv_id, _ = spark
    _seed(A)
    _seed(B)
    _seed(C, lane="personal")
    sudo_requests.file_request("reload", A, reason="a new route")
    sudo_requests.file_request("reload", C)                                  # another room
    observatory._write_approvals(B, {"pending": {"tool": "Bash", "command": "rm old.db"}})
    seed = helper_chat.seed_text(conv_id, _entry(conv_id))
    assert f"title {A} ({A}) needs her sudo password" in seed
    assert f"title {B} ({B}) is waiting for her to approve a command: rm old.db" in seed
    assert f"({C})" not in seed
