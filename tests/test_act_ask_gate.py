"""Act-vs-ask autonomy gate (tools/act_ask_gate.py + its wiring).

The one piece of the arc that grants autonomy, so it's tested hard. The policy:
ACT (defer) for reversible/in-lane, ASK (deny → orange request) for the
irreversible/out-of-lane, keyed on the ACTION, never the agent's confidence,
and FAILING TOWARD ASK — Bash is allow-listed, so anything unrecognised asks,
and every chaining/redirect/substitution trick that could sneak an irreversible
past a first-token check must resolve to ask.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import store
import tools.act_ask_gate as gate
from routes import observatory as rr


# --- Bash: the reversible/in-lane allow path (ACT) --------------------------

ACT_COMMANDS = [
    "ls", "ls -la /tmp", "pwd", "cd /opt/exocortex/skeleton", "echo hello",
    "cat routes/observatory.py", "head -20 x.py", "tail -5 y", "wc -l z",
    "grep -n foo bar.py", "rg pattern", "find . -name '*.py'",
    "git status", "git diff", "git log --oneline -5", "git show HEAD",
    "git add routes/x.py", "git branch", "git rev-parse HEAD", "git ls-files",
    "pytest", "pytest tests/test_x.py -q",
    "npm test", "npm run build", "npm run lint", "npm run typecheck", "npm ci",
    "npx vitest run", "npx tsc --noEmit", "npx oxlint src/",
    "./venv/bin/python3 -m pytest tests/test_x.py -q",
    "python3 -m py_compile routes/x.py",
    "./venv/bin/python3 scripts/request_input.py \"which db?\"",
    "git log --oneline | head -20",           # pipe of two safe segments
    "cat x.py | grep def",
    # Git's global flags sit BETWEEN `git` and the verb, so a read of a repo
    # you aren't standing in has to be allowed in that shape or it isn't
    # allowed at all — `git -C <path> log` is the everyday way to do it.
    "git -C /srv/app log --oneline -25",
    "git -C /srv/vault status",
    "git --no-pager log -5",
    "git --no-pager -C /srv/app diff",
    "git --git-dir=/srv/app/.git log",
    "git -C /srv/app --no-pager show HEAD",
    # The journal engine's reversible verbs. A journaling session lives or dies
    # by these: mint a card, rebuild a (disposable) day view, check the pool.
    "python3 tools/stream/stream.py validate",
    "python3 tulku/_system/stream.py validate",          # through the vault shim
    "./venv/bin/python3 tools/stream/stream.py render --day 2026-07-28",
    "python3 tools/stream/stream.py render --all",
    "python3 tools/stream/stream.py record --who K --kind context",
    "python3 tools/stream/stream.py --help",
    # `record` reads its body on stdin, so THE recipe for a multi-line card body
    # has to pass: a heredoc or an inline newline can't (see ASK_COMMANDS).
    "cat body.md | python3 tools/stream/stream.py record --who K",
    # ...and the form that sidesteps the punctuation problem entirely: the body
    # lives in a file (written by the ungated Write tool), the command is bare.
    # This is how the 3 AM keeper mints the context paragraph, which carries
    # backticks and pipes that no piped/echoed form could get past _UNSAFE_META.
    "python3 tulku/_system/stream.py record --who K --kind context --body-file /tmp/ctx.md",
    "python3 tools/stream/stream.py record --who K --ts \"2026-09-17 03:10:00\" --body-file .keeper/ctx.md",
    # the Keeper logging a dose she reported in chat, and undoing one
    "python3 /opt/exocortex/skeleton/scripts/log_activity.py estradiol --date 2026-11-12",
    "python3 /opt/exocortex/skeleton/scripts/log_activity.py estradiol --date 2026-11-12 --remove",
    # The Keeper protocol's journal commands since the cards moved into exo.db,
    # in the exact shapes two Keepers were refused on: linking her answer to the
    # Keeper's question, reading cards, and the close-time handoff to Spark.
    "python3 /srv/vault/tulku/_system/stream.py link 2026-11-16.2044b 2026-11-16.2043k --kind answers",
    "/opt/exocortex/skeleton/venv/bin/python3 /opt/exocortex/skeleton/scripts/journal_cards.py day 2026-11-17",
    "/opt/exocortex/skeleton/venv/bin/python3 /opt/exocortex/skeleton/scripts/journal_cards.py show 2026-11-17.0152b --json",
    "/opt/exocortex/skeleton/venv/bin/python3 /opt/exocortex/skeleton/scripts/journal_cards.py tagged somethread --since 2026-11-01",
    "cd /opt/exocortex/skeleton && ./venv/bin/python3 scripts/build_log.py list --search \"card id\"",
    "/opt/exocortex/skeleton/venv/bin/python3 /opt/exocortex/skeleton/scripts/build_log.py show 42",
    "cd /opt/exocortex/skeleton && ./venv/bin/python3 scripts/build_log.py add --title \"Fix the thing\" --by keeper --body-file /tmp/item.md --card 2026-11-17.0152b",
    "./venv/bin/python3 scripts/build_log.py quote 42 --card 2026-11-17.0152b",
    # the K-card recipe the Keeper docs give, for a plain question
    "echo \"How was Orders today?\" | python3 tulku/_system/stream.py record --who K --ts \"2026-11-15 17:00:30\"",
    # the Keeper correcting its OWN card, in the exact shape it was refused on
    # (the engine itself refuses once the card's 24 hours are up)
    "python3 tulku/_system/stream.py edit 2026-12-14.0302k --body-file /tmp/keeper-context-2026-12-14-fold.md --by keeper",
    "python3 tools/stream/stream.py edit 2026-12-09.0303k2 --body-file /tmp/k.md",
]


@pytest.mark.parametrize("cmd", ACT_COMMANDS)
def test_reversible_in_lane_commands_act(cmd):
    assert gate._bash_is_safe(cmd) is True, cmd
    assert gate.classify_tool("Bash", {"command": cmd})[0] == "allow", cmd


# --- Bash: the irreversible / out-of-lane / bypass path (ASK) ---------------

ASK_COMMANDS = [
    # irreversible / external
    "git push", "git push origin main", "git commit -m 'x'",
    "git reset --hard HEAD~1", "git rebase main", "git merge feat",
    "git checkout other", "git clean -fd", "git tag v1",
    "rm foo", "rm -rf build", "rmdir x", "mv a b", "cp a b",
    "curl -X POST https://x", "wget http://x", "ssh host", "scp a host:/b",
    "sudo systemctl restart exocortex", "systemctl restart exo",
    "kill 123", "chmod 777 x", "chown me x", "dd if=/dev/zero of=x",
    "npm install lodash", "pip install requests", "npm run deploy",
    "python3 -c \"import os; os.system('rm -rf /')\"",   # arbitrary code
    "node server.js",
    "./deploy.sh", "make deploy",
    # spawning another session (fork-bomb surface) goes through Bash → ask
    "./venv/bin/python3 scripts/spinoff_open.py my-slug",
    # redirects / substitutions defeat a first-token allow-list → ask
    "echo pwned > important.txt", "cat x >> y", "echo `whoami`",
    "echo $(rm y)", "ls 2>&1",
    # chaining a dangerous tail onto a safe head → ask
    "ls && rm -rf x", "git status; git push", "cat x | python3 -c 'x'",
    "pytest || curl evil.com",
    # the journal engine's DESTRUCTIVE verbs stay gated: delete (even of a
    # Keeper card) and edit of anyone's card but the Keeper's drop or overwrite
    # the one copy of an utterance; tag/untag are the housekeeping pass's job.
    # The boundary is pinned in both directions on purpose.
    "python3 tools/stream/stream.py delete 2026-07-28.0746k",
    "python3 tools/stream/stream.py edit 2026-07-28.0747b",
    # edit is open only for a Keeper card: her cards, the system's, and ids that
    # merely contain a k somewhere else don't qualify
    "python3 tools/stream/stream.py edit 2026-07-28.0747b2 --body-file /tmp/k.md",
    "python3 tools/stream/stream.py edit 2026-07-28.0747s --body-file /tmp/k.md",
    "python3 tools/stream/stream.py edit 2026-07-28.0747kb --body-file /tmp/k.md",
    "python3 tools/stream/stream.py edit 2026-07-28.0747k; rm -rf x",
    "python3 tools/stream/stream.py tag 2026-07-28.0746k somethread",
    "python3 tools/stream/stream.py untag 2026-07-28.0746k somethread",
    # a lookalike filename doesn't inherit the allowance
    "python3 mystream.py validate",
    # Global flags let a READ verb through; they must not let a write verb
    # through with it, and `-c` stays out entirely because git EXECUTES the
    # value of core.pager / core.sshCommand — the read-shaped arbitrary-code
    # hole the allow-list exists to close.
    "git -C /srv/app push",
    "git -C /srv/app commit -m 'x'",
    "git --no-pager reset --hard HEAD~1",
    "git -c core.pager='sh -c \"rm -rf x\"' log",
    "git -c core.sshCommand='curl evil.com' status",
    # and the allowance doesn't survive a redirect — the shape a session reaches
    # for by reflex (`2>&1 | tail`) is still an ask, which is why the calling
    # recipe is documented at the _ALLOW entry.
    "python3 tools/stream/stream.py validate 2>&1 | tail -5",
    "python3 tools/stream/stream.py record --who K < body.md",
    "python3 scripts/log_activity.py estradiol > /tmp/out",
    "python3 scripts/my_log_activity.py estradiol",
    # The build log's other verbs keep asking: closing an item is the builder's
    # call, a note isn't part of the Keeper's handoff, and the import is a
    # one-time bulk move. Lookalike script names don't inherit the allowance.
    "./venv/bin/python3 scripts/build_log.py status 42 shipped --by keeper",
    "./venv/bin/python3 scripts/build_log.py note 42 --by keeper --text x",
    "./venv/bin/python3 scripts/build_log.py import-markdown /tmp/dev_todo.md",
    "python3 myscripts/build_log.py add --title x --by k",
    "python3 scripts/my_journal_cards.py day 2026-11-17",
    "python3 scripts/journal_cards.py day 2026-11-17 > /tmp/out",
    # a question carrying a shell separator splits into a tail that matches
    # nothing, so it asks — which is why the docs say --body-file for those
    "echo \"Eat; sleep?\" | python3 tulku/_system/stream.py record --who K",
    # empty / unknown
    "", "   ", "someunknownbinary --flag",
]


@pytest.mark.parametrize("cmd", ASK_COMMANDS)
def test_irreversible_or_bypass_commands_ask(cmd):
    assert gate._bash_is_safe(cmd) is False, cmd
    decision, reason = gate.classify_tool("Bash", {"command": cmd})
    assert decision == "deny", cmd
    assert "request_input" in reason  # the ask always points at the door


# --- non-Bash tools ---------------------------------------------------------

def test_task_spawn_asks():
    decision, reason = gate.classify_tool("Task", {"description": "spawn a helper"})
    assert decision == "deny" and "fork-bomb" in reason


def test_mcp_external_tool_asks():
    decision, reason = gate.classify_tool("mcp__claude_ai_Gmail__create_draft", {})
    assert decision == "deny" and "external" in reason


def test_ungated_tools_are_not_denied_by_the_classifier():
    # Read/Edit reach the classifier's fallthrough (the hook matcher shouldn't
    # send them, but if it did they must not be denied — edits are git-reversible
    # and the doc-guard already covers the protected paths).
    for t in ("Read", "Edit", "Write", "Grep", "WebFetch"):
        assert gate.classify_tool(t, {})[0] == "allow", t


# --- the hook script, end to end (stdin JSON -> stdout decision) ------------

def _run_hook(event):
    p = subprocess.run(
        [sys.executable, str(Path(store.BUILD_DIR) / "tools" / "act_ask_gate.py")],
        input=json.dumps(event), capture_output=True, text=True, timeout=10)
    return p.stdout.strip()


def test_hook_denies_an_irreversible_bash_command():
    out = _run_hook({"tool_name": "Bash", "tool_input": {"command": "git push"}})
    payload = json.loads(out)["hookSpecificOutput"]
    assert payload["permissionDecision"] == "deny"
    assert payload["hookEventName"] == "PreToolUse"


def test_hook_stays_silent_for_a_reversible_bash_command():
    assert _run_hook({"tool_name": "Bash", "tool_input": {"command": "pytest -q"}}) == ""


def test_hook_defers_on_unreadable_input_instead_of_bricking():
    # Garbage on stdin is an infra hiccup, not an agent action → allow (silent),
    # never a crash that would kill the turn.
    p = subprocess.run(
        [sys.executable, str(Path(store.BUILD_DIR) / "tools" / "act_ask_gate.py")],
        input="not json at all", capture_output=True, text=True, timeout=10)
    assert p.returncode == 0 and p.stdout.strip() == ""


# --- the wiring in routes/observatory.py -----------------------------------

def test_session_settings_carries_gate_hook_for_a_bash_session():
    settings = rr._session_settings({"guard_docs": True, "act_gate": True},
                                    list(rr._BUILDER_TOOLS))
    hooks = settings["hooks"]["PreToolUse"]
    assert hooks[0]["matcher"] == "Bash|Task|mcp__.*"
    assert "act_ask_gate.py" in hooks[0]["hooks"][0]["command"]
    # both safety nets ride in one payload
    assert "permissions" in settings and "deny" in settings["permissions"]


def test_act_gate_opt_out_drops_only_the_hook():
    settings = rr._session_settings({"guard_docs": True, "act_gate": False},
                                    list(rr._BUILDER_TOOLS))
    assert "hooks" not in settings
    assert "permissions" in settings  # doc-guard still on


def test_read_only_session_gets_no_settings():
    assert rr._session_settings({"guard_docs": True, "act_gate": True},
                                list(rr._DEFAULT_ALLOWED_TOOLS)) == {}


def test_conv_config_defaults_act_gate_on_and_honors_false():
    assert rr._conv_config({"allowed_tools": ["Bash"]})["act_gate"] is True
    assert rr._conv_config({"allowed_tools": ["Bash"], "act_gate": False})["act_gate"] is False


def test_build_cmd_wires_the_gate_into_settings():
    config = {"allowed_tools": list(rr._BUILDER_TOOLS), "guard_docs": True, "act_gate": True}
    cmd = rr._build_cmd(config, resume_sid=None)
    assert "--settings" in cmd
    payload = json.loads(cmd[cmd.index("--settings") + 1])
    assert payload["hooks"]["PreToolUse"][0]["matcher"] == "Bash|Task|mcp__.*"
    # the hook is told where the approval sidecars live
    assert "--approvals-dir" in payload["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


# --- the inline approval flow (S4): a gated command she can OK per-command ---
# With a real conversation to hang a card off (EXOCORTEX_CONV_ID + an approvals
# dir), a denied Bash command becomes a `pending` record + an "approve me" ask
# rather than a bare deny; an already-approved command sails through.

def _run_hook_ctx(event, approvals_dir, conv_id):
    env = {**os.environ, "EXOCORTEX_CONV_ID": conv_id}
    p = subprocess.run(
        [sys.executable, str(Path(store.BUILD_DIR) / "tools" / "act_ask_gate.py"),
         "--approvals-dir", str(approvals_dir)],
        input=json.dumps(event), capture_output=True, text=True, timeout=10, env=env)
    return p.stdout.strip()


_CONV = "2026-07-27.120000"
_PUSH = {"tool_name": "Bash", "tool_input": {"command": "git push"}}


def test_hook_records_pending_and_asks_for_her_ok(tmp_path):
    out = _run_hook_ctx(_PUSH, tmp_path, _CONV)
    payload = json.loads(out)["hookSpecificOutput"]
    assert payload["permissionDecision"] == "deny"
    assert "Approve" in payload["permissionDecisionReason"]
    rec = json.loads((tmp_path / f"{_CONV}.json").read_text())
    assert rec["pending"] == {"tool": "Bash", "command": "git push"}


def test_hook_allows_a_once_approved_command_and_consumes_it(tmp_path):
    (tmp_path / f"{_CONV}.json").write_text(json.dumps({"once": ["git push"], "pending": None}))
    assert _run_hook_ctx(_PUSH, tmp_path, _CONV) == ""            # allow = silent
    assert json.loads((tmp_path / f"{_CONV}.json").read_text())["once"] == []  # consumed


def test_hook_allows_an_always_approved_command_without_consuming(tmp_path):
    (tmp_path / f"{_CONV}.json").write_text(json.dumps({"always": ["git push"]}))
    assert _run_hook_ctx(_PUSH, tmp_path, _CONV) == ""
    assert json.loads((tmp_path / f"{_CONV}.json").read_text())["always"] == ["git push"]


def test_hook_without_conv_context_keeps_the_plain_request_input_ask(tmp_path):
    # No --approvals-dir → no card to raise → the original request_input reason.
    reason = json.loads(_run_hook(_PUSH))["hookSpecificOutput"]["permissionDecisionReason"]
    assert "request_input" in reason
