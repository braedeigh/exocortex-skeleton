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
