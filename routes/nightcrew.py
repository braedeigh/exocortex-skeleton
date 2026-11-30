"""Night crew — the overnight fix queue and the morning review surface.

Plain English: overnight, agents build small changes — from what she wrote in
her journal yesterday (the "day" source) or from dev notes she green-lit —
each in a throwaway git worktree on its own branch, and the overnight script
runs the tests itself. A day change that passes a ship guard is merged and made
live by the script, through the same merge door her tap uses (merge_run);
everything else waits for her. In the morning this
endpoint hands the Observatory's third lane one card per attempt, so the whole
night is a short stack of finished things waiting for a yes or a no. A yes
(merge) goes live by itself — frontend build + a sudo-free gunicorn reload —
and a merged card grows a revert tap that undoes exactly that merge and goes
live again, so trying a change on the real site is a safe way to review it.
The same undo lives on a plain server-rendered page at /night
(templates/night.html), which works even when the React app doesn't.

Two files back it, both in the vault:
  - dev_notes.json  — her notes; an `approved` judgment is the green light (lock 1).
    Set by her moon tap OR by the crew nominating for itself
    (tools/nightcrew/nominate.py, the newest never-answered notes from the
    last week); either way the moon shows lit. Un-mooning appends `open`, so
    the note can be proposed again — only approved / unsure / denied stop
    the nominator. A worker that
    found a note ambiguous leaves `night_questions` on it; she answers by
    editing the note, which clears the questions and re-queues it.
  - night_runs.json — one record per attempt, written by the overnight worker

Eligibility is NOT decided here. It lives in tools/nightcrew/triage.py so it
can be unit-tested away from HTTP, and because the rule that matters (a filter
checks facts, it never judges) is easier to hold in one small pure module.

Touches: tools/nightcrew/triage.py, store.py, frontend NightCrewLane.tsx,
templates/night.html, scripts/nightcrew_run.py (calls merge_run, _go_live).

Prompt that produced this: "automate the easy tasks and make like a checklist
of things it has done for me so I can go see what it did ... these fixes run at
night."
"""
import os
import re
import signal
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from urllib.parse import urlencode

from flask import jsonify, redirect, render_template, request, send_file

import devnote_judgments
import store
from tools.nightcrew import triage

SKELETON = Path(__file__).resolve().parents[1]

# The verdicts a finished attempt can carry. `ready` is the only one that
# offers a merge; the other two are informational and cost her a tap to clear.
TERMINAL = ("ready", "failed", "parked")


def _set_live(run_ids, value):
    """One line of go-live status on the run record(s) ("building the
    frontend…", "live", "stuck: …") — the card reads it verbatim. Takes one
    run id or a list: the night crew makes a whole night live in one go."""
    ids = {run_ids} if isinstance(run_ids, str) else set(run_ids)
    with store.mutate("night_runs.json", {"runs": []}) as data:
        for r in data.get("runs", []) or []:
            if isinstance(r, dict) and r.get("id") in ids:
                r["live"] = value


# How long a go-live waits for live turns to end before giving up and leaving
# the reload for later. Long enough for an ordinary turn; short enough that one
# wedged session can't hold a merge hostage all morning.
_QUIET_WAIT_SEC = 300
_QUIET_POLL_SEC = 10


def _live_turn_count():
    """How many conversations are mid-turn right now, judged by
    _effective_running rather than the bare `running` flag — so a session
    stranded by an earlier crash can't block a reload forever.

    Cross-worker this leans on `last_at`, which the turn relay heartbeats
    every 30s (observatory._HEARTBEAT_SEC); without that heartbeat this count
    would go blind to any turn older than ten minutes, which is exactly the
    kind of long turn most worth not cutting off.

    Imported lazily because routes.observatory drags in a good deal of the app
    and this module is imported at startup."""
    from routes.observatory import _effective_running
    index = store.read("bot_chats/index", {})
    if not isinstance(index, dict):
        return 0
    return sum(1 for conv_id, entry in index.items()
               if isinstance(entry, dict) and _effective_running(conv_id, entry))


def _wait_for_quiet(run_id, sleep_fn=time.sleep, now_fn=time.monotonic):
    """Wait until nothing is mid-turn, up to _QUIET_WAIT_SEC. True if the room
    went quiet (or already was), False if it timed out with a turn still live.
    Injected clock/sleep so the tests don't."""
    deadline = now_fn() + _QUIET_WAIT_SEC
    announced = False
    while True:
        busy = _live_turn_count()
        if not busy:
            return True
        if now_fn() >= deadline:
            return False
        if not announced:
            _set_live(run_id, f"built — holding the reload while {busy} live "
                              f"session{'' if busy == 1 else 's'} finish"
                              f"{'es' if busy == 1 else ''}…")
            announced = True
        sleep_fn(_QUIET_POLL_SEC)


def service_master_pid():
    """The running site's gunicorn master, found through systemd — for a
    caller that isn't a gunicorn worker (scripts/nightcrew_run.py runs from
    cron, so its own parent is a shell). None unless the process systemd
    names really is gunicorn: signalling the wrong process is worse than not
    reloading."""
    import config
    try:
        pid = int(subprocess.run(["systemctl", "show", config.SERVICE_NAME, "-p", "MainPID",
                                  "--value"], capture_output=True, text=True,
                                 timeout=10).stdout.strip() or 0)
        if pid > 1 and b"gunicorn" in Path(f"/proc/{pid}/cmdline").read_bytes():
            return pid
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def _go_live(run_id, reload_target=None):
    """Make the checkout that just changed (merge or revert) BE the running
    site: rebuild the frontend, then signal gunicorn's master to reload.

    Why this is sudo-free: the frontend is static files served from
    frontend/dist/, so a rebuild is live on the next refresh — and the
    service template runs gunicorn WITHOUT --preload, so a SIGHUP to the
    master (this worker's parent process) gracefully re-imports the Python
    code into fresh workers. No systemctl, no root. The healthcheck timer
    (deploy/exocortex-healthcheck.*) is the net under the reload.

    `reload_target` says whose master to signal: by default this worker's
    parent (a merge tapped in the app), or a function returning a pid —
    service_master_pid for the night crew's cron script, where None means
    "couldn't find the site to reload" and the card says so.

    Runs in a background thread (_start_go_live): the build takes ~30s and
    the merge response shouldn't hang on it. Progress lands on the run
    record via _set_live, which the card shows verbatim.

    The reload is graceful for HTTP and brutal for agents: fresh workers
    replace the old ones, and a live turn's relay thread lives INSIDE a
    worker, so reloading mid-turn kills the relay and strands the reply
    half-written. Tapping Approve is not a request to stop whatever else is
    talking, so this waits for the room to go quiet first.
    """
    build = subprocess.run(["npm", "run", "build"],
                           cwd=str(SKELETON / "frontend"),
                           capture_output=True, text=True, timeout=900)
    if build.returncode != 0:
        tail = ((build.stdout or "") + (build.stderr or "")).strip().splitlines()[-3:]
        _set_live(run_id, "stuck: the frontend build failed — the change is "
                          "merged but the site still runs the old build. "
                          + " / ".join(tail))
        return
    if not _wait_for_quiet(run_id):
        _set_live(run_id, "built and merged, reload held — a session is still "
                          "mid-turn and reloading now would cut its reply off. "
                          "The change goes live on the next reload or restart.")
        return
    if reload_target is not None:
        master = reload_target()
        if not master:
            _set_live(run_id, "stuck: built, but the running site's server couldn't be "
                              "found to reload — restart the service to finish going live")
            return
    try:
        # By default this worker's parent IS the gunicorn master. PID 1 would
        # mean there's no master over us (a dev run) — nothing to reload.
        ppid = master if reload_target is not None else os.getppid()
        if ppid > 1:
            os.kill(ppid, signal.SIGHUP)
    except OSError as e:
        _set_live(run_id, f"stuck: built, but the reload signal failed ({e}) "
                          "— restart the service to finish going live")
        return
    _set_live(run_id, "live")


def _start_go_live(run_id):
    """The thread wrapper tests stub out — nothing else belongs here."""
    _set_live(run_id, "going live — building the frontend…")
    threading.Thread(target=_go_live, args=(run_id,), daemon=True).start()


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _runs():
    data = store.read("night_runs.json", {"runs": []})
    runs = data.get("runs", []) if isinstance(data, dict) else []
    return [r for r in runs if isinstance(r, dict)]


def _notes():
    return store.read("dev_notes.json", {"tabs": {}}).get("tabs", {})


# --- the two doors: merge a night branch in, revert one back out -----------
# Plain functions, not routes, so every caller goes through the same refusals:
# the lane's Merge/Revert taps, the night crew's auto-ship
# (scripts/nightcrew_run.py), and the /night backup page. Each returns
# (body, http status). Neither starts go-live — the caller does, because a
# web tap and a cron script reload the site differently.

def _tracked_changes():
    """Uncommitted changes to tracked files in the live checkout.

    Tracked modifications only (-uno): those are what a merge or revert would
    tangle with. An untracked scratch file can't corrupt either — git aborts
    by itself if one would be overwritten — and letting one block the door
    would freeze the whole lane behind any stray draft in the checkout."""
    return subprocess.run(["git", "-C", str(SKELETON), "status", "--porcelain",
                           "--untracked-files=no"],
                          capture_output=True, text=True).stdout.strip()


def merge_run(run_id, auto=False):
    """Merge one `ready` run's agent/ branch into the live checkout.

    Refuses on anything it isn't sure about: only a ready run (a failed
    branch is kept for reading, never for merging); only a clean --no-ff
    merge, aborting on a conflict, because resolving one is a conversation,
    not a tap; and never under uncommitted tracked work, so her changes and
    the crew's stay separable (the refusal carries `dirty: True`, which the
    night crew turns into "held", not "failed"). On success the run is marked
    merged with its merge commit's sha, which is what lets revert_run undo
    exactly this change. `auto` records that nobody tapped it."""
    run = next((r for r in _runs() if r.get("id") == run_id), None)
    if run is None:
        return {"ok": False, "error": "no such run"}, 404
    if run.get("status") != "ready":
        return {"ok": False, "error": f"only a ready run can merge (this one is "
                                      f"{run.get('status')})"}, 409
    branch = run.get("branch")
    if not branch or not branch.startswith("agent/"):
        return {"ok": False, "error": "run has no agent/ branch"}, 409
    if _tracked_changes():
        return {"ok": False, "dirty": True,
                "error": "you have uncommitted changes — commit or stash "
                         "them first so the crew's work stays separable"}, 409

    merged = subprocess.run(
        ["git", "-C", str(SKELETON), "merge", "--no-ff", "-m",
         f"merge nightcrew {branch}: {(run.get('request') or run.get('note_text', ''))[:60]}",
         branch],
        capture_output=True, text=True)
    if merged.returncode != 0:
        subprocess.run(["git", "-C", str(SKELETON), "merge", "--abort"], capture_output=True)
        return {"ok": False, "error": "wouldn't merge cleanly — aborted, nothing changed",
                "detail": (merged.stdout or merged.stderr).strip()[:400]}, 409

    # Record the merge on the run, with the sha the revert door needs.
    sha = subprocess.run(["git", "-C", str(SKELETON), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    with store.mutate("night_runs.json", {"runs": []}) as data:
        for r in data.get("runs", []) or []:
            if isinstance(r, dict) and r.get("id") == run_id:
                r["status"] = "merged"
                r["merged_at"] = _now()
                r.pop("ship_held", None)
                if auto:
                    r["auto"] = True
                if sha:
                    r["merge_commit"] = sha
    return {"ok": True, "branch": branch,
            "note": "merged — going live now (frontend build + reload); "
                    "give it ~30 seconds"}, 200


def revert_run(run_id):
    """Undo one merged run in the live checkout: `git revert -m 1` of exactly
    its recorded merge commit. Same refusal discipline as merge_run — only a
    `merged` run that recorded its merge commit (reverting by guesswork is
    the sure-footedness this door must not fake), never under uncommitted
    tracked work, and a conflicted revert aborts with nothing changed. The
    branch itself is untouched: the work survives for another look."""
    run = next((r for r in _runs() if r.get("id") == run_id), None)
    if run is None:
        return {"ok": False, "error": "no such run"}, 404
    if run.get("status") != "merged":
        return {"ok": False, "error": f"only a merged run can revert (this one is "
                                      f"{run.get('status')})"}, 409
    sha = run.get("merge_commit")
    if not sha:
        return {"ok": False, "error": "this run predates revert support — its merge "
                                      "commit wasn't recorded, so undo it by hand"}, 409
    if _tracked_changes():
        return {"ok": False, "dirty": True,
                "error": "you have uncommitted changes — commit or stash "
                         "them first so the undo stays separable"}, 409

    # -m 1 names the mainline parent: "undo what the merge brought in,
    # keep everything that was already on main".
    reverted = subprocess.run(
        ["git", "-C", str(SKELETON), "revert", "--no-edit", "-m", "1", sha],
        capture_output=True, text=True)
    if reverted.returncode != 0:
        subprocess.run(["git", "-C", str(SKELETON), "revert", "--abort"], capture_output=True)
        return {"ok": False, "error": "wouldn't revert cleanly — aborted, nothing changed",
                "detail": (reverted.stdout or reverted.stderr).strip()[:400]}, 409

    with store.mutate("night_runs.json", {"runs": []}) as data:
        for r in data.get("runs", []) or []:
            if isinstance(r, dict) and r.get("id") == run_id:
                r["status"] = "reverted"
                r["reverted_at"] = _now()
    return {"ok": True, "note": "reverted — going live now; the branch is still "
                                "there if you want another look"}, 200


# How far back the /night backup page reaches.
BACKUP_DAYS = 14


def _backup_runs():
    """The night crew's runs from the last BACKUP_DAYS, newest first, for the
    /night page. Pick proposals are left out — they were never built."""
    since = (datetime.now() - timedelta(days=BACKUP_DAYS)).isoformat(timespec="seconds")
    runs = [r for r in _runs() if r.get("status") != "picked"
            and (r.get("finished") or "") >= since]
    runs.sort(key=lambda r: r.get("finished") or "", reverse=True)
    return runs


def register(app):

    @app.route("/api/nightcrew")
    def nightcrew_state():
        """Everything the third lane draws, in one call.

        `queue` is what tonight would attempt; `runs` is what last night did.
        They're returned together because the lane shows both at once — the
        morning question is "what happened" and "what's teed up next", and
        splitting them into two round-trips would only make the lane flicker.
        """
        result = triage.triage(_notes())
        runs = list(_runs())
        for r in runs:
            r.setdefault("source", "night")

        # EVERY finished branch belongs in this room, not just the night crew's.
        # The room was never about a crew — its own header says so: it's the
        # finished-and-waiting room, defined by STATE rather than by who made
        # the work. A daytime session's branch is in exactly that state, and it
        # was showing up nowhere here while a separate page answered the same
        # question in different words. Two surfaces answering "what's waiting
        # for me?" is how a system starts disagreeing with itself.
        #
        # Keyed by BRANCH so nothing is drawn twice, and the night run wins the
        # tie: it carries screenshots, a real test result and a merge path that
        # a bare branch has none of. A night run that never got a branch (it
        # broke before the worktree existed) is already in `runs` and nothing
        # here drops it.
        from routes import branches as branch_source
        seen = {r.get("branch") for r in runs if r.get("branch")}
        runs += [branch_source.as_card(b) for b in branch_source.collect()
                 if b["branch"] not in seen]

        # Cards that ask something of her float to the top — ready (a merge
        # tap), then picked (a would-you-want judgment), then still-being-built,
        # then failed, then parked; same law the other two lanes use. Sorted
        # AFTER the two sources are joined, so a branch and a night run of the
        # same age sit together rather than in two blocks: newest first inside
        # a status (the stable first sort), then status (the second).
        runs.sort(key=lambda r: r.get("finished") or "", reverse=True)
        order = {"ready": 0, "picked": 1, "working": 2, "failed": 3, "parked": 4}
        runs.sort(key=lambda r: order.get(r.get("status"), 5))

        return jsonify({
            "queue": result["eligible"],
            "turned_away": result["rejected"],
            "runs": runs,
            "spend": {
                # "Last night" has to mean last night: the header figure counts
                # only runs finished in the past 24h. The all-time total rides
                # along so a month of quiet $2 nights stays visible somewhere.
                "night_usd": round(sum(
                    r.get("cost_usd") or 0 for r in runs
                    if (r.get("finished") or "") >= (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
                ), 2),
                "total_usd": round(sum(r.get("cost_usd") or 0 for r in runs), 2),
            },
        })

    @app.route("/api/nightcrew/notes/<note_id>/greenlight", methods=["POST"])
    def nightcrew_greenlight(note_id):
        """Her ✓ — lock 1. Lights or unlights one dev note.

        Inline on the note card by design (Terra's cut): a separate triage page
        is a threshold, and thresholds don't get crossed at 11 PM. The tap is
        allowed to be wrong; triage.py is the net under it, and the response
        says immediately whether the net caught it so the card can show her.
        """
        want = bool((request.get_json(silent=True) or {}).get("night", True))
        # The moon tap is a judgment like any other, so it lands in the same
        # append-only record the browser writes to (devnote_judgments.py) —
        # one judgment store, not two. Un-mooning appends `open` rather than
        # erasing: the fact that she lit it and changed her mind is the
        # material for seeing whether the crew's picking is improving.
        found = None
        with store.mutate("dev_notes.json", {"tabs": {}}) as data:
            for notes in (data.get("tabs") or {}).values():
                for note in notes or []:
                    if isinstance(note, dict) and note.get("id") == note_id:
                        devnote_judgments.append(
                            note, "approved" if want else "open", by="moon")
                        found = dict(note)
        if found is None:
            return jsonify({"ok": False, "error": "no such note"}), 404

        eligible, reason = triage.check(found)
        return jsonify({"ok": True, "night": want,
                        "eligible": eligible, "reason": reason})

    @app.route("/api/nightcrew/shot/<run_id>/<name>")
    def nightcrew_shot(run_id, name):
        """A before/after PNG for one run.

        These images are photographs of her actual app with her actual data in
        it — journal text, names, health notes. They live in the VAULT
        (EXOCORTEX_DATA_DIR/nightcrew_shots/), never in this shareable repo,
        and this route sits behind the app's normal auth gate like every other
        /api path.

        Both path segments are whitelisted rather than sanitised: `..`, slashes
        and anything else outside the allowed shapes simply don't match, so
        there's no traversal to get wrong.
        """
        if name not in ("before.png", "after.png"):
            return jsonify({"error": "no such shot"}), 404
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", run_id or ""):
            return jsonify({"error": "bad run id"}), 400
        path = (store.DATA_DIR / "nightcrew_shots" / run_id / name).resolve()
        root = (store.DATA_DIR / "nightcrew_shots").resolve()
        if not path.is_file() or root not in path.parents:
            return jsonify({"error": "no such shot"}), 404
        return send_file(path, mimetype="image/png")

    @app.route("/api/nightcrew/runs/<run_id>/merge", methods=["POST"])
    def nightcrew_merge(run_id):
        """Her Merge tap. The work is merge_run — the one door through which
        a night branch reaches the live checkout, shared with the night
        crew's auto-ship and refusing on anything it isn't sure about (see
        its note). A merge that lands GOES LIVE by itself (_start_go_live:
        frontend build + gunicorn reload), so approve means approve.
        [prompt: "if I approve it … that merges to the production server" /
        "Build the things worth doing"]
        """
        body, status = merge_run(run_id)
        if body.get("ok"):
            _start_go_live(run_id)
        return jsonify(body), status

    @app.route("/api/nightcrew/runs/<run_id>/revert", methods=["POST"])
    def nightcrew_revert(run_id):
        """Her Revert tap — undo of one merged run through revert_run (the
        same door the /night backup page uses), then live again the same way
        a merge goes live. Trying a change on the real site is a safe way to
        review it because backing out is one tap.
        [prompt: "a Revert button on merged cards" / "Build the things
        worth doing"]
        """
        body, status = revert_run(run_id)
        if body.get("ok"):
            _start_go_live(run_id)
        return jsonify(body), status

    @app.route("/api/nightcrew/runs/<run_id>/feedback", methods=["POST"])
    def nightcrew_feedback(run_id):
        """One line of her judgment onto a run record — why she discarded a
        ready run, cleared a parked one, or regretted a merge. It lands in
        night_runs.json, which already keeps failure reasons forever on the
        principle that the branch is the corpse and the lesson is the humus;
        her verdicts are the same soil. Read back in the tune-up sitting,
        never analyzed automatically.
        [prompt: "for maybe the first week or so … record what I wanted it
        to do or disapproved of so we can iterate on it"]"""
        note = ((request.get_json(silent=True) or {}).get("note") or "").strip()
        if not note:
            return jsonify({"ok": False, "error": "note required"}), 400
        hit = False
        with store.mutate("night_runs.json", {"runs": []}) as data:
            for run in data.get("runs", []) or []:
                if isinstance(run, dict) and run.get("id") == run_id:
                    run["her_note"] = note
                    hit = True
        return (jsonify({"ok": True}) if hit
                else (jsonify({"ok": False, "error": "no such run"}), 404))

    @app.route("/api/nightcrew/runs/<run_id>/pick", methods=["POST"])
    def nightcrew_pick_verdict(run_id):
        """Her judgment on a "picked" card (pick-only mode — the crew proposes,
        works nothing). Two verdicts:

          approve — "would want this": `approved` on the card and on the
            note's judgments. That is the green light, so the approvals are the
            ready-made queue for whenever the crew does work.
          reject — "not this": `unsure` on the note (why, below), so the
            nominator never proposes it again (the refugium rule —
            re-proposing a spared note is how trust dies).

        Either verdict can carry a why (`note`), same soil as /feedback.
        """
        data_in = request.get_json(silent=True) or {}
        verdict = data_in.get("verdict")
        if verdict not in ("approve", "reject"):
            return jsonify({"ok": False, "error": "verdict must be approve or reject"}), 400
        note = (data_in.get("note") or "").strip()
        run = next((r for r in _runs() if r.get("id") == run_id), None)
        if run is None:
            return jsonify({"ok": False, "error": "no such run"}), 404
        if run.get("status") != "picked":
            return jsonify({"ok": False,
                            "error": f"only a picked card takes this (this one is "
                                     f"{run.get('status')})"}), 409
        with store.mutate("night_runs.json", {"runs": []}) as data:
            for r in data.get("runs", []) or []:
                if isinstance(r, dict) and r.get("id") == run_id:
                    r["verdict"] = verdict
                    r["judged_at"] = _now()
                    if note:
                        r["her_note"] = note
                    r["dismissed"] = True   # judged is answered — off the stack
        # BOTH verdicts land on the note now, not just the refusal — the note is
        # the one judgment store (devnote_judgments.py), and an approval that
        # only ever existed on a run record is how 23 notes ended up not knowing
        # they'd been judged.
        #
        # `reject` maps to `unsure`, not `denied`, for the same reason the
        # backfill did it: this card has two buttons, so "not this" has to carry
        # both "I don't want it" and "I can't tell what this is" — and the
        # recorded reasons say it's mostly the second. `unsure` still stops the
        # crew re-proposing it (is_answered), but she can bring it back by
        # editing the note. A real denial needs its reason, and that's collected
        # in the notes browser where there's room to ask.
        landed = {"approve": "approved", "reject": "unsure"}[verdict]
        with store.mutate("dev_notes.json", {"tabs": {}}) as notes:
            for tab_notes in (notes.get("tabs") or {}).values():
                for n in tab_notes or []:
                    if isinstance(n, dict) and n.get("id") == run.get("note_id"):
                        devnote_judgments.append(n, landed, text=note, by="card")
        return jsonify({"ok": True, "verdict": verdict, "landed": landed})

    @app.route("/api/nightcrew/runs/<run_id>/dismiss", methods=["POST"])
    def nightcrew_dismiss(run_id):
        """Clear one card off the morning stack.

        Only ever marks the record dismissed — the branch itself is left for
        the 14-day sweep, and a failed run's reason is kept forever so the next
        worker on that note can read why the last one couldn't (Terra: the
        branch is the corpse, the lesson is the humus).
        """
        hit = False
        with store.mutate("night_runs.json", {"runs": []}) as data:
            for run in data.get("runs", []) or []:
                if isinstance(run, dict) and run.get("id") == run_id:
                    run["dismissed"] = True
                    hit = True
        return (jsonify({"ok": True}) if hit
                else (jsonify({"ok": False, "error": "no such run"}), 404))

    @app.route("/night")
    def night_page():
        """The plain backup undo page: the last BACKUP_DAYS of crew runs, each
        merged one with a Revert button. Server-rendered (templates/night.html)
        and free of the React app on purpose — the crew may change the
        Observatory screen and ship it live, and a broken Observatory must not
        be able to hide its own Revert buttons. Behind the normal login gate,
        like every page that isn't public."""
        return render_template("night.html", runs=_backup_runs(),
                               message=request.args.get("msg"),
                               failed=request.args.get("bad") == "1")

    @app.route("/night/<run_id>/revert", methods=["POST"])
    def night_page_revert(run_id):
        """The backup page's Revert: a plain form post through revert_run,
        then back to the page with the result in words. Post-redirect-get, so
        a refresh can't send the revert twice."""
        body, _status = revert_run(run_id)
        if body.get("ok"):
            _start_go_live(run_id)
            return redirect("/night?" + urlencode({"msg": "Reverted — going live again "
                                                          "in about 30 seconds."}))
        return redirect("/night?" + urlencode({"msg": body.get("error", "couldn't revert"),
                                               "bad": "1"}))
