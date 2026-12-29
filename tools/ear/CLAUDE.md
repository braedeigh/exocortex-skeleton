# The ear — notes for a Claude session on the listening Mac

You are probably running on the **Mac that listens**, in a
clone of this repo, at `tools/ear/`. The main exocortex app runs on a separate
Linux server; nothing here runs there. The repo-level `CLAUDE.md` above this
folder is written for that server: **ignore its server steps** (`systemctl`,
`scripts/session_done.py`, `scripts/request_input.py`, the build log, pytest on
the whole suite). They don't exist or don't apply on this Mac. Its
plain-language comment rules still apply: every file opens with a plain-English
block, notes describe the code as it is now, names are whole words.

`README.md` beside this file is the user-facing guide. Read the top block of
each file before editing it. When explaining, use plain words, keep Terminal
instructions to **short single lines** (long pasted commands break), and
keep the screen gentle: nothing that flashes or moves fast; the colour tint
is meant to be faint.

## How it runs on this Mac

```
launchd agent  ~/Library/LaunchAgents/org.exocortex.ear.plist
  └ opens  ~/Applications/The Ear.app        (so macOS will grant it the microphone)
      └ Contents/MacOS/ear                   (tiny compiled C stub, see stub_source)
          └ Contents/Resources/launch.sh     (exports EXO_EAR_URL / EXO_EAR_SECRET, execs ↓)
              └ venv/bin/python3 ear.py …    (the listener; stdout+stderr → ear.log)
                  ├ window.py               (page server on http://127.0.0.1:8765/?k=<key>)
                  └ popup.py <page url>     (second process: the full-screen window, pywebview)
```

- State folder: `~/.local/share/exo-ear/` — `ear.log` (everything both
  processes print), `heard.jsonl`, `spool.jsonl`, `paused`, `quiet`,
  `window_key`, `ear.pid`, `lifx.json`.
- Reinstall / update: `git pull` then `./venv/bin/python3 ear.py --install`
  (a bare `--install` reuses the installed url, secret and options).
  Stop for good: `./venv/bin/python3 ear.py --uninstall`.
- To run by hand for debugging, uninstall first (only one ear may hold the
  microphone and port 8765), then: `./venv/bin/python3 ear.py --url … --secret …`.
  `--dry-run` needs no server. The url and secret are in the installed
  `launch.sh`, or the server's `/api/ear/setup` page when logged in.
- The venv python here was 3.9 (Apple's command line tools). Code must keep
  working on 3.9: every file has `from __future__ import annotations`; don't
  use `match`, `X | Y` outside annotations, or other 3.10+ syntax at runtime.

## What the pop-up should do

`popup.py` asks the ear's `/state` door every 0.3 s for the "picture"
(`window.py` describes it). `Popper.feed` turns pictures into "show"/"hide":
show when the draft has text or live words, an entry is sending, the Keeper
is thinking, a reply is still playing, or a new entry arrives; hide 20 s after
all of that stops. Showing is `show_quietly`: `orderFrontRegardless` on
pywebview's native NSWindow, so it comes up **without taking the keyboard** from
the app she's typing in. Clicking into the page gives it the keyboard. The window
is frameless, the size of the main screen, `on_top`, set to show on every Space
and over full-screen apps. Hide/Esc in the page call `window.pywebview.api.hide`.

## The open bug (as of 2026-12-29): the pop-up never appears

What the log showed after a reinstall, with nothing appearing on speech:

```
pop-up: started as process 61607
pop-up: starting (python 3.9.6, …/tools/ear/venv/bin/python3)
pop-up: pywebview ? loaded
pop-up: covering the main screen: 1440x900
pop-up: window made, hidden until you speak; handing over to pywebview
pop-up: watching the ear
```

No `show:` line ever followed, and no `Traceback`. So the window process runs,
but `Popper` never asked for "show". Not yet known: did the ear actually hear
speech then (look for `◉ hearing` / `+ <words>` lines in `ear.log`), and could the
pop-up read `/state`? Later code logs `reached the ear; it is '<state>'` or
`the ear didn't answer at …` once each, which answers the second question.

The Mac also showed **three Python icons in the Dock**. Cause: when the ear was
stopped (reinstall, launchd) its pop-up kept running and reconnected to the
new ear (same port and key), and pywebview makes each one a regular app with
a Dock icon. Fixed in code: the pop-up exits when its parent ear goes, makes
itself an accessory app (no Dock icon), and the ear stops its pop-up on
SIGTERM. **Leftovers from before that fix still need killing by hand:**
`pkill -f popup.py` (then reinstall).

Ways to look, in order:
1. `ps aux | grep -E "ear.py|popup.py" | grep -v grep`: one ear and one pop-up
   is right.
2. `tail -40 ~/.local/share/exo-ear/ear.log` after talking for a few sentences.
3. `curl -s "http://127.0.0.1:8765/state?k=$(cat ~/.local/share/exo-ear/window_key)"`
   while talking: `draft.text` or `draft.live` should fill. If they stay empty,
   the bug is upstream (hearing or transcription), not in the pop-up.
4. If the picture is busy but no `show:` line appears, the pop-up's `watch`
   loop is stuck or `Popper` disagrees. Run `popup.py` by hand with the page
   url from the log (`window: …`) to watch it live.
5. If `show:` is logged and `shown without taking the keyboard` follows but
   nothing is visible, it's the AppKit side (`show_quietly`, window level,
   Spaces, the hidden first show). The fallback is pywebview's own
   `window.show()`, which works but takes the keyboard.

## Changing code from this Mac

The server's checkout is the main copy and pushes to `main` on its own. To avoid
a clash, **commit on a branch** (e.g. `ear-mac-fixes`), push the branch, and
tell the owner. A session on the server merges it. Keep `tests/test_ear.py`
passing if you can run it (it needs the server's dev setup; if you can't,
say so). Every Mac-only step must print what it did to stdout (it lands in
`ear.log`) and fall back loudly, never silently: every macOS behaviour here
was wrong on its first try.
