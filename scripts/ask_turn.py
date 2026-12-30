#!/usr/bin/env python3
"""ask_turn.py — the process one Ask reply lives in.

Plain English: when she sends a question on the Ask page, the web server
writes a small job file and starts this script in a session of its own
(setsid), then goes back to serving pages. This script runs the reply start to
finish (askturn.run_turn): starts the bare `claude`, writes the words into the
live file as they come, saves the finished reply, and gives the chat its
title. It's out of the web worker for the reason scripts/turn_host.py is: a
worker exits on every reload and recycle, and a reply hosted in one would stop
mid-sentence.

    ask_turn.py <job-file.json>

Touches: askturn.py (the reply itself), askstore.py (through it).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    if len(sys.argv) != 2:
        print("usage: ask_turn.py <job-file.json>", file=sys.stderr)
        return 2
    job_path = Path(sys.argv[1])
    # Read the job, then delete it: it has done its work once read.
    try:
        job = json.loads(job_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"unreadable job: {e!r}", file=sys.stderr)
        return 2
    finally:
        try:
            job_path.unlink()
        except OSError:
            pass

    # Land on the same data the web worker that started us uses — set before
    # askstore/askturn are imported, so nothing caches another root.
    import store
    if job.get("data_dir"):
        store.DATA_DIR = Path(job["data_dir"])
    import askturn
    if job.get("ask_dir"):
        askturn.ASK_DIR = Path(job["ask_dir"])
    if job.get("claude_bin"):
        askturn.CLAUDE_BIN = job["claude_bin"]
    outcome = askturn.run_turn(job)
    return 0 if outcome["status"] != "error" else 1


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main())
