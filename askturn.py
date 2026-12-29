"""How Ask runs one reply: a bare `claude -p`, in an empty room, that only searches the web.

**What this is, in plain English.** When she asks Ask something, a Claude Code
process answers it, using the box's own Claude login, so there is no API bill.
But it must not be one of the exocortex's agents. So the command this file
builds turns off everything that makes it one:

  - `--safe-mode` — no CLAUDE.md, no skills, no plugins, no hooks (so no
    journal capture), no MCP servers. The login still works.
  - `--strict-mcp-config` with an empty server list, and `--setting-sources ""`
    — belt and braces for the same two things: no outside tools, no settings
    files from anywhere.
  - `--tools WebSearch,WebFetch` — the only two tools it has. It can't read
    files, run commands or reach her vault.
  - `--system-prompt` — Claude Code's own coding-agent instructions are
    replaced by a short chat-assistant one, carrying only the one or two lines
    she wrote about herself (askstore.profile).
  - its working folder is an empty room under /var/tmp, outside every repo.

A reply runs in its own process (scripts/ask_turn.py, started with setsid) for
the reason the Observatory's turns do (scripts/turn_host.py): a web worker
exits on every reload and every `--max-requests` recycle, and a reply hosted
in one would stop mid-sentence. The host writes the reply's words, as they
arrive, into a small "live" file that the page tails (routes/ask.py), and
writes the finished reply into the database (askstore.py).

Memory between questions is Claude Code's own: each reply leaves a session id,
and the next question resumes it with `--fork-session`, so every reply is a
branch point. Retry and Edit simply branch again from the reply before.

Touches: askstore.py (messages, profile, attached files), scripts/ask_turn.py
(the process that calls run_turn), routes/ask.py (starts it, tails the live
file), tests/test_ask.py.

Prompt that produced it: "function as much like browser Claude as possible ...
it should know only very vaguely who I am ... more like a search engine than
like my exocortex agents."
"""
import base64
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import askstore
import store

CLAUDE_BIN = os.environ.get("EXOCORTEX_CLAUDE_BIN", "claude")

# Where Ask's turns run and leave their passing files: the empty room (the
# working folder), the live files and the job files. /var/tmp because it is
# outside every repo and survives a reboot; overridable for tests.
DEFAULT_ASK_DIR = Path("/var/tmp/exo-ask")
ASK_DIR = Path(os.environ.get("EXOCORTEX_ASK_DIR") or DEFAULT_ASK_DIR)

TOOLS = ("WebSearch", "WebFetch")

_STOP_POLL_SEC = 1.0
_LIVE_FLUSH_SEC = 0.08
_TITLE_TIMEOUT_SEC = 60


def room_dir():
    return ASK_DIR / "room"


def live_path(chat_id):
    return ASK_DIR / "live" / f"{chat_id}.jsonl"


def job_path(chat_id):
    return ASK_DIR / "jobs" / f"{chat_id}.json"


# --- The command --------------------------------------------------------------

def system_prompt(profile, today=None):
    """The whole of what Ask is told: be a plain, helpful chat assistant; this
    is roughly who's asking; search when it helps. Nothing else about her."""
    today = today or datetime.now().strftime("%A, %B %-d, %Y")
    lines = [
        "You are Claude, a helpful AI assistant made by Anthropic, talking with a "
        "person in a simple chat window — like claude.ai.",
        f"Today is {today}.",
        "",
        "Answer the question directly and clearly. Use Markdown when it helps — "
        "headings, lists, tables, fenced code blocks with a language — and plain "
        "prose when it doesn't. Match the length to the question.",
        "",
        "You can search the web and fetch pages. Use them whenever the answer "
        "depends on current facts, prices, news, or anything you're not sure of; "
        "don't mention that you are using tools. When you use a source, you may "
        "link it inline with a Markdown link, but do NOT add a 'Sources' list at "
        "the end: the sources are shown to the person separately.",
        "",
        "You have no access to the person's files or computer, and no memory of "
        "other chats.",
    ]
    about = (profile.get("about") or "").strip()
    if about:
        lines += ["", "About the person (all you know; don't bring it up unless relevant):",
                  about]
    return "\n".join(lines)


def build_cmd(model, resume_sid, profile, tools=TOOLS):
    """The `claude` invocation for one Ask reply. See the top of the file for
    why each switch is there; tests/test_ask.py holds the line on them."""
    cmd = [CLAUDE_BIN, "-p",
           "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--input-format", "stream-json",
           # Everything that would make it an exocortex agent, off.
           "--safe-mode",
           "--setting-sources", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}',
           "--disable-slash-commands",
           # Only the web, and pre-approved so it never stops to ask.
           "--tools", ",".join(tools),
           "--system-prompt", system_prompt(profile)]
    if tools:
        cmd += ["--allowedTools", ",".join(tools)]
    if model:
        cmd += ["--model", model]
    if resume_sid:
        cmd += ["--resume", resume_sid, "--fork-session"]
    return cmd


def agent_env():
    """The environment a reply runs with: this one, minus anything that says
    which exocortex session or data folder it belongs to — it belongs to none."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("EXOCORTEX_") and not k.startswith("TULKU_")}
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    return env


def content_blocks(chat_id, text, attachments):
    """Her message as Claude Code's streaming input wants it: each attached
    file as a block of its own kind, then her words."""
    blocks = []
    for item in attachments or []:
        path = askstore.upload_path(chat_id, str(item.get("id", "")))
        if path is None:
            continue
        data = path.read_bytes()
        kind = item.get("kind")
        if kind == "image":
            ext = path.suffix.lower().lstrip(".")
            blocks.append({"type": "image", "source": {
                "type": "base64", "media_type": askstore.IMAGE_TYPES.get(ext, "image/png"),
                "data": base64.b64encode(data).decode()}})
        elif kind == "pdf":
            blocks.append({"type": "document", "source": {
                "type": "base64", "media_type": askstore.PDF_TYPE,
                "data": base64.b64encode(data).decode()}, "title": item.get("name") or path.name})
        else:
            blocks.append({"type": "text", "text":
                           f"<file name=\"{item.get('name') or path.name}\">\n"
                           f"{data.decode('utf-8', 'replace')}\n</file>"})
    blocks.append({"type": "text", "text": text or "(see the attached file)"})
    return blocks


def _transcript_preamble(history):
    """The chat so far as plain text, for the one case where Claude Code has
    lost the session to resume (its files cleaned away): the next reply starts
    fresh but still knows what was said."""
    parts = []
    for message in history:
        who = "Me" if message["role"] == "user" else "You"
        parts.append(f"{who}: {message['body']}")
    return ("(Earlier in this conversation — continue from here:)\n\n"
            + "\n\n".join(parts) + "\n\n(My new message:)\n\n")


# --- Where the reply's sources come from ---------------------------------------
# A web search comes back as a tool result holding `Links: [{title, url}, ...]`;
# a fetched page is its tool call's url. The chips under a reply are the pages
# it actually linked to, then the pages it fetched; if it linked none, the top
# few search results.

_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_SOURCES_TAIL_RE = re.compile(
    r"\n+[ \t]*(?:\*\*|#+[ \t]*)?Sources?:?(?:\*\*)?:?[ \t]*\n"
    r"(?:[ \t]*(?:[-*]|\d+\.)[ \t]+.*\n?)+\s*\Z", re.IGNORECASE)


def search_links(tool_result_content):
    """The {title, url} pairs in one WebSearch result."""
    if isinstance(tool_result_content, list):
        text = "\n".join(block.get("text", "") for block in tool_result_content
                         if isinstance(block, dict))
    else:
        text = str(tool_result_content or "")
    found = []
    decoder = json.JSONDecoder()
    start = text.find("Links:")
    while start != -1:
        bracket = text.find("[", start)
        if bracket == -1:
            break
        try:
            links, end = decoder.raw_decode(text, bracket)
        except ValueError:
            break
        for link in links if isinstance(links, list) else []:
            if isinstance(link, dict) and str(link.get("url", "")).startswith("http"):
                found.append({"title": str(link.get("title") or ""), "url": link["url"]})
        start = text.find("Links:", end)
    return found


def _key(url):
    parsed = urlparse(url)
    return (parsed.netloc.lower().removeprefix("www."), parsed.path.rstrip("/"))


def split_sources(body, searched, fetched, limit=8):
    """Strip a trailing "Sources:" list off the reply, if the model wrote one
    anyway, and work out the chips. Returns (body, sources)."""
    tail = _SOURCES_TAIL_RE.search(body)
    if tail:
        body = body[:tail.start()].rstrip()
    linked = [{"title": title, "url": url} for title, url in _LINK_RE.findall(
        body + (tail.group(0) if tail else ""))]
    titles = {_key(link["url"]): link["title"] for link in searched}
    picked = linked + list(fetched)
    if not picked:
        picked = list(searched)[:5]
    sources, seen = [], set()
    for link in picked:
        key = _key(link["url"])
        if key in seen:
            continue
        seen.add(key)
        title = titles.get(key) or link.get("title") or ""
        sources.append({"url": link["url"], "title": title.strip(),
                        "site": urlparse(link["url"]).netloc.lower().removeprefix("www.")})
        if len(sources) >= limit:
            break
    return body, sources


# --- Starting a reply ------------------------------------------------------------

def spawn_host(chat_id, reply_id, question_id, resume_sid, model, first_turn):
    """Start a reply in its own process. True once it's away.

    The job goes in a file, not argv, the way the Observatory's does: the host
    reads it and deletes it. Its own session (setsid), so a web worker
    exiting can't take the reply with it."""
    host = Path(__file__).resolve().parent / "scripts" / "ask_turn.py"
    job = job_path(chat_id)
    job.parent.mkdir(parents=True, exist_ok=True)
    job.write_text(json.dumps({
        "chat_id": chat_id, "reply_id": reply_id, "question_id": question_id,
        "resume_sid": resume_sid, "model": model, "first_turn": bool(first_turn),
        # Told, not inherited — the host must land on the same data as the
        # worker that started it (same reasoning as observatory._spawn_host).
        "data_dir": str(store.DATA_DIR), "ask_dir": str(ASK_DIR), "claude_bin": CLAUDE_BIN,
    }), encoding="utf-8")
    with open(job.with_suffix(".log"), "ab") as errors:
        proc = subprocess.Popen([sys.executable, str(host), str(job)],
                                stdin=subprocess.DEVNULL, stdout=errors, stderr=errors,
                                start_new_session=True)
    askstore.set_turn_pid(chat_id, proc.pid)
    return True


# --- Running a reply ------------------------------------------------------------

class _Live:
    """The live file the page tails: one JSON line per piece of the reply.
    Flushed on a short timer rather than per word — same trade as the
    Observatory's sidecar (observatory._LIVE_FLUSH_SEC)."""

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "w", encoding="utf-8")
        self.last_flush = 0.0

    def put(self, event, now=False):
        self.file.write(json.dumps(event) + "\n")
        if now or time.monotonic() - self.last_flush > _LIVE_FLUSH_SEC:
            self.file.flush()
            self.last_flush = time.monotonic()

    def close(self):
        try:
            self.file.flush()
            self.file.close()
        except OSError:
            pass


def _friendly_error(text):
    """Her words for a failed reply. A dead login is the common real one, and
    it has a fix she can do from the phone (Settings → Claude login)."""
    lowered = (text or "").lower()
    if any(word in lowered for word in ("oauth", "401", "not logged in", "/login",
                                        "authentication", "invalid api key")):
        return "Claude's login on this box needs renewing — sign in again from Settings."
    if "rate limit" in lowered or "usage limit" in lowered:
        return "Claude's usage limit is reached for now. Try again a bit later."
    tail = (text or "").strip().splitlines()[-3:]
    return " ".join(tail)[:400] or "The reply failed."


def _read_turn(proc, live, chat_id):
    """Read one claude process to its end. Returns what the turn produced:
    the reply's words, its sources, the session id, and how it ended."""
    body = ""
    session_id = None
    searched, fetched = [], []
    searches = {}            # tool_use id -> "search" / "fetch"
    result = None
    stopped = threading.Event()

    def watch_for_stop():
        while proc.poll() is None:
            if askstore.stop_requested(chat_id):
                stopped.set()
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    proc.terminate()
                return
            time.sleep(_STOP_POLL_SEC)

    threading.Thread(target=watch_for_stop, daemon=True).start()
    for line in proc.stdout:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("session_id"):
            session_id = event["session_id"]
        kind = event.get("type")
        if kind == "stream_event":
            inner = event.get("event") or {}
            block = inner.get("content_block") or {}
            delta = inner.get("delta") or {}
            # A new run of text after a search: a paragraph break between them.
            if inner.get("type") == "content_block_start" and block.get("type") == "text":
                if body and not body.endswith("\n\n"):
                    gap = "\n\n" if not body.endswith("\n") else "\n"
                    body += gap
                    live.put({"t": "text", "d": gap})
            elif inner.get("type") == "content_block_start" and block.get("type") == "tool_use":
                live.put({"t": "status", "d": "Searching the web" if block.get("name") == "WebSearch"
                          else "Reading a page"}, now=True)
            elif delta.get("type") == "text_delta" and delta.get("text"):
                body += delta["text"]
                live.put({"t": "text", "d": delta["text"]})
            elif delta.get("type") == "thinking_delta":
                live.put({"t": "status", "d": "Thinking"})
        elif kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    if block.get("name") == "WebSearch":
                        searches[block.get("id")] = "search"
                    elif block.get("name") == "WebFetch":
                        url = str((block.get("input") or {}).get("url") or "")
                        if url.startswith("http"):
                            fetched.append({"title": "", "url": url})
        elif kind == "user":
            content = (event.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if (isinstance(block, dict) and block.get("type") == "tool_result"
                        and searches.get(block.get("tool_use_id")) == "search"):
                    searched.extend(search_links(block.get("content")))
        elif kind == "result":
            result = event
    proc.wait()
    return {"body": body, "session_id": session_id, "searched": searched,
            "fetched": fetched, "result": result, "stopped": stopped.is_set()}


def _start_claude(cmd, blocks):
    room_dir().mkdir(parents=True, exist_ok=True)
    stderr_f = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=stderr_f, cwd=str(room_dir()), text=True, bufsize=1,
                            env=agent_env(), start_new_session=True)
    proc.stdin.write(json.dumps({"type": "user",
                                 "message": {"role": "user", "content": blocks}}) + "\n")
    proc.stdin.close()
    return proc, stderr_f


def _stderr_text(stderr_f):
    try:
        stderr_f.seek(0)
        return stderr_f.read().decode("utf-8", "replace")[-4000:]
    except OSError:
        return ""
    finally:
        stderr_f.close()


def run_turn(job):
    """Write one reply, start to finish. Called by scripts/ask_turn.py.

    Always ends the same way, however the turn went: the reply row is
    finished (done, stopped or error), then the live file gets its last
    line, then the chat is released and the live file removed — in that
    order, so a page that sees the end can already read the finished reply."""
    chat_id, reply_id = job["chat_id"], job["reply_id"]
    question = askstore.get_message(job["question_id"])
    profile = askstore.profile()
    live = _Live(live_path(chat_id))
    outcome = {"body": "", "sources": [], "session_id": None, "status": "error",
               "error": "The reply never started."}
    try:
        blocks = content_blocks(chat_id, question["body"], question["attachments"])
        resume = job.get("resume_sid")
        turn = None
        for attempt in (1, 2):
            proc, stderr_f = _start_claude(build_cmd(job.get("model"), resume, profile), blocks)
            turn = _read_turn(proc, live, chat_id)
            errors = _stderr_text(stderr_f)
            lost_session = resume and "no conversation found" in errors.lower()
            if attempt == 1 and lost_session and not turn["body"]:
                # Claude Code no longer has the session to resume: start
                # fresh, carrying the chat so far as text.
                history = [m for m in askstore.messages(chat_id)
                           if m["id"] < question["id"] and m["status"] != "pending"]
                blocks[-1] = {"type": "text",
                              "text": _transcript_preamble(history) + blocks[-1]["text"]}
                resume = None
                continue
            break
        result = turn["result"] or {}
        body = turn["body"] or (result.get("result") if isinstance(result.get("result"), str) else "")
        body, sources = split_sources(body, turn["searched"], turn["fetched"])
        if turn["stopped"]:
            outcome = {"body": body, "sources": sources, "session_id": turn["session_id"],
                       "status": "stopped", "error": None}
        elif proc.returncode != 0 or result.get("is_error"):
            outcome = {"body": body, "sources": sources, "session_id": None, "status": "error",
                       "error": _friendly_error(
                           (result.get("result") if result.get("is_error") else "") or errors)}
        else:
            outcome = {"body": body, "sources": sources, "session_id": turn["session_id"],
                       "status": "done", "error": None}
    except Exception as e:      # the reply must end with words, never "thinking" forever
        outcome["error"] = f"The reply failed: {e}"
    finally:
        askstore.finish_reply(reply_id, outcome["body"], outcome["sources"],
                              outcome["session_id"], outcome["status"], outcome["error"])
        live.put({"t": "done", "status": outcome["status"]}, now=True)
        live.close()
        askstore.release_turn(chat_id)
        try:
            live_path(chat_id).unlink()
        except OSError:
            pass
    if job.get("first_turn") and outcome["status"] == "done":
        write_title(chat_id, question["body"], outcome["body"])
    return outcome


# --- A short title, the way claude.ai gives one --------------------------------

def write_title(chat_id, question, answer):
    """Ask a small model for a few-word title for the chat, once, after its
    first reply. Same neutral switches, no tools. A failure keeps the title
    it already has (the start of her question)."""
    cmd = [CLAUDE_BIN, "-p", "--safe-mode", "--setting-sources", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers": {}}',
           "--disable-slash-commands", "--tools", "", "--no-session-persistence",
           "--model", "haiku",
           "--system-prompt", "You write short titles for chats. Reply with the title only."]
    prompt = ("Write a 2–6 word title, in sentence case, for a chat that began like this. "
              "No quotes, no ending punctuation.\n\nQuestion: " + question[:1500]
              + "\n\nStart of the answer: " + answer[:600])
    try:
        done = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                              timeout=_TITLE_TIMEOUT_SEC, cwd=str(room_dir()), env=agent_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    title = (done.stdout or "").strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else ""
    title = title.strip().strip('"\'“”*#').rstrip(".").strip()
    if title and len(title) <= 80:
        askstore.rename_chat(chat_id, title, by_hand=False)
        return title
    return None
