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
keep the screen gentle: nothing that flashes or moves fast. The state tint
is meant to be **readable from across the room** (she checks it from bed):
a clear steady glow for listening, a stronger one for hearing, always a
1.5 s fade, never a flash. The background wave stays faint and slow.

## How it runs on this Mac

```
launchd agent  ~/Library/LaunchAgents/org.exocortex.ear.plist
  └ opens  ~/Applications/The Ear.app        (so macOS will grant it the microphone)
      └ Contents/MacOS/ear                   (tiny compiled C stub, see stub_source)
          └ Contents/Resources/launch.sh     (exports EXO_EAR_URL / EXO_EAR_SECRET, execs ↓)
              └ venv/bin/python3 ear.py …    (the listener; stdout+stderr → ear.log)
                  ├ window.py               (page server on http://127.0.0.1:8765/?k=<key>)
                  ├ popup.py <page url> [big-after]  (second process: the window, pywebview; run by the
                  │                          program in ~/Applications/Open The Ear.app, see below)
                  ├ voice/venv/bin/python3 voice/hear.py    (the hearing: Parakeet on 127.0.0.1:8767)
                  └ voice/venv/bin/python3 voice/serve.py   (third process, only once the voice is
                                             set up and designed: the Keeper's voice on 127.0.0.1:8766)

~/Applications/Exocortex.app                 (pressed by her, or started by the ear; see below)
  └ Contents/MacOS/exocortex                 (Python inside, like Open The Ear: the Dock says Exocortex)
      └ Contents/Resources/launch.sh  →  exocortex desktop.py --url <EXO_EAR_URL>
          (the window, and its door on 127.0.0.1:8770; log ~/.local/share/exo-desktop/desktop.log)
```

- State folder: `~/.local/share/exo-ear/` — `ear.log` (everything all three
  processes print), `heard.jsonl`, `spool.jsonl`, `paused`, `quiet`,
  `window_key`, `ear.pid`, `lifx.json`, `sounds/` (the cue wavs),
  `audio/<date>/<time>.m4a` (the sound of each saved entry; `--no-audio`
  turns it off, and the entry's line in `heard.jsonl` names its file),
  `voice/keeper.wav` + `keeper.json` (the designed voice) and
  `voice/replies/` (the last ten minutes of spoken replies).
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

## The Exocortex app

`desktop.py` is the whole Exocortex in one window of its own, with a Dock
icon that says Exocortex; "pull up my coding sessions" and a clicked notice
open there. `ear.py --install` builds `~/Applications/Exocortex.app` beside
the other two (`install_desktop_app`), tries it for real with
`program_works`, and leaves it out, loudly, if that fails.

- **Private mode is off, and the bundle id is its own** (`org.exocortex.app`).
  pywebview's default private mode wipes the app's whole website store,
  cookies and all, when a window is made, and the Mac keeps one store per app.
  The pop-up runs in private mode inside Open The Ear, so the login could not
  live there. The server's cookie lasts 90 days and is refreshed on every
  visit: signed in once, it holds while she uses it. It must be the https
  address (the cookie is https-only).
- **One window, reused.** A new page replaces the one showing; back and
  forward work. Closing it quits the app and gives back its memory.
- **Its door**: `POST /open {"path": "/…"}` and `POST /focus` on
  127.0.0.1:8770 (`--app-port`), key in `~/.local/share/exo-desktop/key`.
  Only a path starting with "/" opens, always on the address the app was
  started with, never one sent to it.
- **`Ear.open_on_screen`** tries, in order: the door; then, if the app is
  installed, writes the path to `~/.local/share/exo-desktop/next` and runs
  `open -a` (the app opens that page at start, or on a Dock reopen); then the
  browser, logging `the Exocortex app isn't installed; opening in the browser`.
- **On Linux** (the server, which has no ear): `python3 desktop.py --install
  --url https://…` makes `tools/ear/desktop-venv` (system packages, for GTK's
  WebKit) and `~/.local/share/applications/exocortex.desktop`. There it is
  opened by hand from the app grid.

## What never reaches the journal

Whisper was trained on subtitles, so a quiet room decodes to a video outro and
a cough is transcribed as one. This was about **a third of everything saved**.
It is not a confidence problem — the `no_speech_prob < 0.6` gate in
`Transcriber.transcribe` doesn't catch it, because Whisper is confidently
wrong, not unsure. `worth_keeping` instead looks for the two marks of such a
transcript: every sentence is filler (`FILLER_WORDS`) or a known sign-off
(`SIGNOFF_SENTENCES`), or one short sentence repeats `LOOP_REPEATS` times.

**Keep the rule one-sided when you touch it.** It drops an utterance only when
the WHOLE of it says nothing; one real sentence keeps everything. A cough in
the journal is visible and deletable, a dropped thought is gone and unknowable,
so `FILLER_WORDS` deliberately leaves out words that turn up in real sentences
("like", "please", "time") even though sign-offs use them. `_sentences` strips
apostrophes, so the sets hold only the plain spelling — Whisper punctuates the
same sign-off both ways, and matching missed half of them until it did.

## Hearing

`FastTranscriber` posts each stretch of sound to `voice/hear.py` (Parakeet, on
the graphics chip): 4 s of talk in about 0.1 s on the 8 GB M1, where Whisper
`small` on the processor took 1.5 s idle and 12-18 s in real use. So the same model also
does the live words, every 0.25 s, on the whole stretch so far. It is kept at
half precision (1.3 GB, not 2.5): the same words on every recording compared,
and memory is what makes this Mac slow. If it can't answer, Whisper is loaded
then, and let go once Parakeet is back.

## Voices and sounds

- **Only the Keeper has a voice.** `Ear.speak(..., speaker="keeper")` (only
  `await_reply`'s real reply) goes through `_speak_streamed`: `serve.py` sends
  the sound while still making it, `reply_stream.HoldBack` waits until it can
  play through without a gap (about a second), and `reply_stream.py`, a small
  program, plays it. No sound within `--voice-timeout` (20 s): `say -o
  <file>.wav`, else plain `say`. The clone model is the **4-bit** one on
  purpose: on an 8 GB M1 the bf16 one made sound slower than it plays, so every
  reply timed out and nobody ever heard the designed voice.
  Each fallback logs `keeper voice: … using the Mac voice instead` and why.
  `self.speaking` is the program playing it, so the ear is deaf only while it
  plays: every frame is judged by when it was recorded (`heard_itself`). The page gets `words_per_minute` from the
  sound's real length and `levels` (its loudness shape, 20 a second).
- **House has a voice too** (`speaker="house"`, the "hi house" mode in
  `modes.py`, run by `Ear.feed_mode` / `tick_mode` / `send_mode_entry`).
  `serve.py` holds every designed voice (`keeper.wav`, `house.wav`, one clone
  model) and `/speak` takes `"voice"`; with no `house.wav` it answers 404 and
  the ear uses the Mac voice Moira (`--house-voice`), logging why. A house
  request is never spooled (`Sender.send(keep=False)`) and never journaled.
- **Spark has one too** (`speaker="spark"`, "hey Spark" coding mode, the SPARK
  row in `modes.py`; `spark.wav`, Mac fallback Karen, `--spark-voice`). It
  `stays` (the hour is its own, even while it answers) and `send_on_silence`.
  "Back to journal" ends any mode (`modes.BACK_TO_JOURNAL`); a fairy's reply
  with `leave: true` (routes/ear.py LEAVE_MARKER) ends it once it has played.
- **The voice venv is separate** (`voice/venv`, Python 3.12 via `uv`,
  `sh voice/setup.sh`). `ear.py` never imports it; it starts `serve.py` as a
  subprocess (pid logged, stopped at exit, and `serve.py` exits when its
  parent changes, like the pop-up). The mlx calls are all in
  `voice/engine.py`; argument names were read from mlx-audio 0.6.13.
- **The ear speaks in sounds** (`sounds.py`, `Cues` in ear.py, played on the
  light's state changes): listening chime (startup, after resume, after a
  reply ends; ≥10 s apart), blip (hearing), thinking (once per wait), sent,
  saved, notice. A cue never sets `self.speaking`. Its own lines go to the
  page as `speaking` with `speaker: "ear"`, `aloud: false`. Nothing of the
  ear's is spoken: a warning (`speak(..., warning=True)`, e.g. the mic
  giving pure silence) plays the `error` cue even with the switch off and
  stays on the page in red (`speaking.warning`). The Read-aloud switch,
  `--no-speak` and `--no-sounds` silence the other cues.
- **Her voice level** goes to the page as a named `event: level` about ten
  times a second while she talks, through a newest-only slot per page
  (`window.Watcher`), never the picture queue, and never in `/state`.

## What the pop-up should do

`popup.py` asks the ear's `/state` door every 0.3 s for the "picture"
(`window.py` describes it). `Popper.feed` turns pictures into
"show"/"hide"/"open"/"shrink": show when the draft has text or live words, an
entry is sending, the Keeper is thinking, a reply is still playing, or a new
entry arrives; hide 20 s after all of that stops. Showing is `show_quietly`:
`orderFrontRegardless` on pywebview's native NSWindow, so it comes up
**without taking the keyboard** from the app she's typing in. Clicking into
the page gives it the keyboard. The window has a normal title bar, is `on_top`, and is
set to show on every Space and over full-screen apps. Esc in the page calls
`window.pywebview.api.close`; the red button and Cmd-W reach the same place.

**Its own Dock icon** (`mac_window.py`). The Mac names a Dock icon after the
app bundle a program runs from, so `Open The Ear.app`'s main program has Python
loaded inside it: with no arguments it is the opener, with a script it runs the
script. `ear.py` starts `popup.py` through it. `--install` tries it for real and
falls back to a plain opener and a plain-Python window with no Dock icon.
Minimizing calls `Popper.close`, so the next entry brings the window back.

**Two sizes, chosen by whether she's at the keyboard.** `seconds_since_touch()`
reads `CGEventSourceSecondsSinceLastEventType` (Quartz, already a pywebview
dependency — no new install). Under `--big-after` seconds since her last
keyboard or mouse event it opens **little**: a `PANEL_WIDTH x PANEL_HEIGHT`
panel off the right edge, centred down it — or wherever she last dragged it
(`use_remembered_place`). Longer than that she's away from
the machine, so it opens **big**: the whole screen, which is the across-the-room
view the state tint was sized for. Speech is not an input event, so narrating
from bed keeps that number climbing — that is what makes the rule work.

Two rules keep it from being twitchy, and both matter:
- The size is settled **once per show** and never judged again while it's up.
  A window that resized itself under her eyes mid-reply would be horrible.
- The one exception runs in **one direction only**: big drops to little when
  she touches the keyboard (`TOUCH_SECONDS`), because the whole screen is in
  the way the moment she types. Little never grows on its own, so the two
  sizes cannot flap. A size she picked by hand (`resize_by_hand`) is exempt.

`apply_size` is the single door for both shapes, so a show never leaves the
window in whatever shape it had last time. The page follows the **window**
rather than being told: `fitShape` in `window.html` adds `small` to the body
whenever the window is narrower than `PANEL_AT_MOST`, and the "little panel"
block in the stylesheet steps everything down. There is **no bar along the
bottom of the screen** any more.

## If the pop-up doesn't appear

The 2026-12-29 bug ("the pop-up never appears") is **fixed** — `ear.log` on
2026-12-30 shows the full cycle working:

```
pop-up: show: something is in flight
pop-up: shown without taking the keyboard (orderFrontRegardless)
pop-up: hide: quiet for a while
pop-up: hidden, and the keyboard handed back
```

It was two faults, both closed: a pop-up left running by a stopped ear
reconnected to the new one (so several piled up, each with its own Dock icon),
and nothing said whether `Popper` had asked for "show" at all. The pop-up now
exits when its parent ear goes, has the one Dock icon described above, is
stopped by the ear on SIGTERM, and logs `reached the ear; it is '<state>'`
or `the ear didn't answer at …` once each. If stale ones from before that fix
ever turn up: `pkill -f popup.py`, then reinstall.

Ways to look, in order, if it goes quiet again:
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
   Spaces). The fallback is pywebview's own `window.show()`, which works but
   takes the keyboard.
6. If it appears in the wrong size, the `change_shape` line in the log says
   which it went to and where ("the little panel on the right (360x440 at
   1056,230)"). A shape change asked from the watching thread is **silently
   ignored** by macOS — that is what `change_shape`'s `AppHelper.callAfter`
   is for, and it looks exactly like nothing happening.

## Changing code from this Mac

The server's checkout is the main copy and pushes to `main` on its own. To avoid
a clash, **commit on a branch** (e.g. `ear-mac-fixes`), push the branch, and
tell the owner. A session on the server merges it. Keep `tests/test_ear.py`
passing if you can run it (it needs the server's dev setup; if you can't,
say so). Every Mac-only step must print what it did to stdout (it lands in
`ear.log`) and fall back loudly, never silently: every macOS behaviour here
was wrong on its first try.
