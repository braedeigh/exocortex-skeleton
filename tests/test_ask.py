"""Ask — the plain claude.ai-style chat page (askstore.py, askturn.py, routes/ask.py).

What these prove, and why each is worth having:

  - A reply's `claude` runs with none of the exocortex's context: no CLAUDE.md,
    hooks, MCP servers or settings files, only the two web tools, in an empty
    room outside every repo, with only her one line about herself. This is the
    part that would break silently — the page would still work, it would just
    quietly become another exocortex agent.
  - A whole chat works the way it's used, through the real host process
    (scripts/ask_turn.py) against a stub `claude`: ask with a picture
    attached, get a streamed reply with source chips, follow up (it resumes
    the session), Retry and Edit (they branch from the reply before), rename,
    delete.
  - The stream a reconnecting page reads picks up where it left off.
  - A reply whose process died is settled as an error, not left thinking.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from flask import Flask

import askstore
import askturn
from routes import ask

ROOT = Path(__file__).resolve().parent.parent

# A stand-in for `claude`: writes down how it was started, then plays a reply
# in Claude Code's stream-json — some words, a web search, more words and a
# "Sources:" list it was told not to write. The title call (`--tools ""`, plain
# text out) just prints a title.
STUB = r'''
import json, os, sys
argv = sys.argv[1:]
log = os.environ["ASK_STUB_LOG"]
stdin = sys.stdin.read()
with open(log, "a") as f:
    f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "stdin": stdin,
                        "env": sorted(k for k in os.environ if k.startswith("EXOCORTEX_"))}) + "\n")
if "--output-format" not in argv:
    print("Cats and their naps")
    sys.exit(0)
calls = sum(1 for _ in open(log))
sid = "sess-%d" % calls
def out(event):
    event.setdefault("session_id", sid)
    print(json.dumps(event), flush=True)
def delta(text):
    out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}})
out({"type": "system", "subtype": "init", "tools": ["WebSearch", "WebFetch"]})
out({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}})
delta("Cats sleep a lot. ")
out({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "WebSearch"}}})
out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "WebSearch", "input": {"query": "cat sleep"}}]}})
links = [{"title": "Why cats nap", "url": "https://example.org/naps"}, {"title": "Other", "url": "https://other.example/x"}]
out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "Web search results\n\nLinks: " + json.dumps(links) + "\n\nmore"}]}})
out({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}})
delta("About [16 hours](https://example.org/naps) a day.")
delta("\n\nSources:\n- [Why cats nap](https://example.org/naps)\n")
out({"type": "result", "subtype": "success", "is_error": False, "result": "ignored", "total_cost_usd": 0.01})
'''


@pytest.fixture
def ask_env(data_dir, tmp_path, monkeypatch):
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB)
    launcher = tmp_path / "claude"
    launcher.write_text(f"#!/bin/sh\nexec {sys.executable} {stub} \"$@\"\n")
    launcher.chmod(0o755)
    log = tmp_path / "claude_calls.jsonl"
    monkeypatch.setenv("ASK_STUB_LOG", str(log))
    monkeypatch.setenv("EXOCORTEX_CONV_ID", "some-observatory-session")
    monkeypatch.setattr(askturn, "CLAUDE_BIN", str(launcher))
    monkeypatch.setattr(askturn, "ASK_DIR", tmp_path / "ask")

    # Run each reply's host to the end before the request returns, so the
    # test reads a finished chat — the same script, job file and process the
    # live site uses, just waited on.
    def spawn_and_wait(*args):
        real_popen = subprocess.Popen
        started = []

        def popen(cmd, **kwargs):
            proc = real_popen(cmd, **kwargs)
            started.append(proc)
            return proc
        monkeypatch.setattr(askturn.subprocess, "Popen", popen)
        try:
            result = real_spawn(*args)
        finally:
            monkeypatch.setattr(askturn.subprocess, "Popen", real_popen)
        for proc in started:
            proc.wait(timeout=60)
        return result
    real_spawn = askturn.spawn_host
    monkeypatch.setattr(askturn, "spawn_host", spawn_and_wait)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    ask.register(app)

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return app.test_client(), calls


def _flag(argv, name):
    return argv[argv.index(name) + 1]


def test_reply_runs_with_no_exocortex_context(ask_env):
    client, calls = ask_env
    askstore.save_profile({"about": "Lives in a test city; likes short answers."})
    chat = client.post("/api/ask/chats").get_json()["chat"]
    client.post(f"/api/ask/chats/{chat['id']}/send", json={"text": "How long do cats sleep?"})

    reply_call = calls()[0]
    argv = reply_call["argv"]
    # Everything that makes it an exocortex agent is off.
    assert "--safe-mode" in argv and "--strict-mcp-config" in argv
    assert _flag(argv, "--setting-sources") == ""
    assert json.loads(_flag(argv, "--mcp-config")) == {"mcpServers": {}}
    assert "--settings" not in argv and "--append-system-prompt" not in argv
    # Only the web.
    assert _flag(argv, "--tools") == "WebSearch,WebFetch"
    # Its own short instructions, carrying only her line.
    prompt = _flag(argv, "--system-prompt")
    assert "Lives in a test city; likes short answers." in prompt
    # An empty room outside every repo, and nothing saying whose session it is.
    room = Path(reply_call["cwd"])
    assert room == askturn.room_dir() and list(room.iterdir()) == []
    assert not any(parent.joinpath(".git").exists() or parent.joinpath("CLAUDE.md").exists()
                   for parent in [room, *room.parents])
    assert reply_call["env"] == []
    # ...and the room the live site uses is outside every repo as well.
    default = askturn.DEFAULT_ASK_DIR
    assert ROOT not in default.parents and not any(
        (parent / "CLAUDE.md").exists() for parent in default.parents)


def test_a_chat_works_like_claude_ai(ask_env):
    client, calls = ask_env
    chat_id = client.post("/api/ask/chats").get_json()["chat"]["id"]
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    upload = client.post(f"/api/ask/chats/{chat_id}/uploads",
                         data={"file": (__import__("io").BytesIO(png), "cat.png")},
                         content_type="multipart/form-data").get_json()
    assert upload["kind"] == "image"

    # Ask, with the picture: the picture reaches Claude as an image, the reply
    # is saved without the "Sources:" list it wrote, and the pages it drew on
    # become chips — the one it linked, not every search result.
    client.post(f"/api/ask/chats/{chat_id}/send",
                json={"text": "How long do cats sleep?", "attachments": [upload]})
    chat = client.get(f"/api/ask/chats/{chat_id}").get_json()
    question, reply = chat["messages"]
    blocks = json.loads(calls()[0]["stdin"])["message"]["content"]
    assert [b["type"] for b in blocks] == ["image", "text"]
    assert reply["status"] == "done" and not chat["chat"]["running"]
    assert reply["body"] == "Cats sleep a lot. \n\nAbout [16 hours](https://example.org/naps) a day."
    assert [s["url"] for s in reply["sources"]] == ["https://example.org/naps"]
    assert reply["sources"][0]["title"] == "Why cats nap"
    # The written title replaced the first words of the question.
    listed = client.get("/api/ask/chats").get_json()["chats"]
    assert [c["title"] for c in listed] == ["Cats and their naps"]
    assert client.get("/api/ask/chats?q=16 hours").get_json()["chats"][0]["id"] == chat_id
    assert client.get("/api/ask/chats?q=dogs").get_json()["chats"] == []
    first_sid = reply["session_id"]

    # A follow-up resumes the chat's session.
    client.post(f"/api/ask/chats/{chat_id}/send", json={"text": "And kittens?"})
    follow_argv = [c for c in calls() if "--output-format" in c["argv"]][-1]["argv"]
    assert _flag(follow_argv, "--resume") == first_sid and "--fork-session" in follow_argv

    # Retry branches from the reply before the last question, and replaces
    # the last reply rather than adding one.
    client.post(f"/api/ask/chats/{chat_id}/retry")
    retry_argv = [c for c in calls() if "--output-format" in c["argv"]][-1]["argv"]
    assert _flag(retry_argv, "--resume") == first_sid
    messages = client.get(f"/api/ask/chats/{chat_id}").get_json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]

    # Edit changes her last question and asks it again.
    client.post(f"/api/ask/chats/{chat_id}/edit", json={"text": "And old cats?"})
    messages = client.get(f"/api/ask/chats/{chat_id}").get_json()["messages"]
    assert messages[2]["body"] == "And old cats?" and len(messages) == 4
    assert "And old cats?" in [c for c in calls() if "--output-format" in c["argv"]][-1]["stdin"]

    # Her rename sticks; delete takes the chat and its files.
    client.patch(f"/api/ask/chats/{chat_id}", json={"title": "Sleepy cats"})
    assert askstore.rename_chat(chat_id, "Automatic", by_hand=False) is False
    assert client.get("/api/ask/chats").get_json()["chats"][0]["title"] == "Sleepy cats"
    assert client.delete(f"/api/ask/chats/{chat_id}").get_json()["ok"]
    assert client.get("/api/ask/chats").get_json()["chats"] == []
    assert not askstore.uploads_dir(chat_id).exists()


def test_a_second_send_while_replying_is_refused(ask_env):
    client, _calls = ask_env
    chat_id = client.post("/api/ask/chats").get_json()["chat"]["id"]
    assert askstore.claim_turn(chat_id)
    response = client.post(f"/api/ask/chats/{chat_id}/send", json={"text": "hello"})
    assert response.status_code == 409
    assert askstore.messages(chat_id) == []


def test_a_reconnecting_page_picks_the_reply_up_where_it_left_off(ask_env, monkeypatch):
    client, _calls = ask_env
    monkeypatch.setattr(ask, "_STREAM_POLL_SEC", 0)
    chat_id = client.post("/api/ask/chats").get_json()["chat"]["id"]
    askstore.claim_turn(chat_id)
    live = askturn.live_path(chat_id)
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("".join(json.dumps(e) + "\n" for e in (
        {"t": "text", "d": "One "}, {"t": "text", "d": "two "}, {"t": "text", "d": "three"},
        {"t": "done", "status": "done"})))
    body = client.get(f"/api/ask/chats/{chat_id}/stream?from=1").get_data(as_text=True)
    frames = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    assert [f.get("d") for f in frames if f["t"] == "text"] == ["two ", "three"]
    assert frames[-1] == {"t": "end"}


def test_a_reply_whose_process_died_is_settled_as_an_error(ask_env):
    client, _calls = ask_env
    chat_id = client.post("/api/ask/chats").get_json()["chat"]["id"]
    askstore.claim_turn(chat_id)
    askstore.add_message(chat_id, "user", "hello")
    askstore.add_message(chat_id, "assistant", "Hel", status="pending")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    askstore.set_turn_pid(chat_id, dead.pid)
    chat = client.get(f"/api/ask/chats/{chat_id}").get_json()
    assert chat["chat"]["running"] is False
    assert chat["messages"][-1]["status"] == "error" and chat["messages"][-1]["body"] == "Hel"
