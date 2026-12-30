# The ear

An always-on listener for a machine in the room. It hears you talk, transcribes
the words on that machine (nothing leaves it but text), and sends each thought
to your exocortex, where it becomes a journal card in your voice. Say
**"hey exo, …"** and it's recorded as a command instead, and the ear answers
out loud.

Pieces: `ear.py` (the loop), `segmenter.py` (when speech starts and stops),
`draft.py` (when an entry is done), `wake.py` (the "hey exo" test), `window.py`
and `window.html` (the live page), `popup.py` (that page full screen, popping
up when you talk). The server side is `routes/ear.py`.

Everything heard is kept on the listening machine in
`~/.local/share/exo-ear/heard.jsonl`, one line per entry. It is only ever
appended to, so anything that becomes true about an entry afterwards — the
Keeper's answer, which arrives a minute later, or that it was deleted — is a
second line naming the same journal card, folded back onto the entry when the
log is read.

## Install on the listening machine (a Mac)

```
git clone <this repo> exocortex-skeleton       # or copy just tools/ear/
cd exocortex-skeleton/tools/ear
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

## Step 1 — prove it can hear (no server needed)

```
./venv/bin/python3 ear.py --dry-run
```

The first run downloads the Whisper `small` model (about half a gigabyte).
Then it measures the room for a second, prints `listening`, and from there
every sentence you say prints as `note: …` or `command: …`. macOS will ask
for microphone permission the first time. Ctrl-C stops it.

If it hears nothing, `./venv/bin/python3 ear.py --list-devices` shows the
inputs; pass one with `--device <number>`.

## Step 2 — connect it

Logged in to the exocortex in a browser on the same machine, open
`/api/ear/setup`. It shows the url and the secret. Then:

```
export EXO_EAR_URL=https://…      # from that page
export EXO_EAR_SECRET=…           # from that page
./venv/bin/python3 ear.py
```

Each thought now lands on today's journal page with a source chip,
"🎙 voice · <machine>", from the tags `voice` and `via:<machine>` (the
machine's name, or `--device-name` to choose one). If the server
is asleep or unreachable the thought is kept in `~/.local/share/exo-ear/spool.jsonl`
and sent the next time one gets through. Everything heard is also appended
to `~/.local/share/exo-ear/heard.jsonl` on the listening machine.

## The window

While the ear runs it serves one page, on this machine only, that shows what
it is doing. With `pywebview` installed (it is in `requirements.txt`) the
page **covers the whole screen when you start talking** and puts itself away
about twenty seconds after things settle. It comes up without taking the
keyboard from whatever you're typing in; **click into it** to type there.
It shows on every desktop and over apps in full screen.

- **The background** is softly tinted with the ear's state (blue while it
  hears you, teal while an entry is open, magenta while the Keeper thinks,
  green when sent, amber when saved quietly). The cards stay plain. Same
  colours as the bulb.
- **The words** appear one at a time in the middle of the screen and slide
  left as you speak, and the same for what the Keeper says back. While you
  talk these come from a small, fast model and can be rough; at each pause
  the proper transcript takes over. `--no-live-words` turns the rough ones
  off (words then come at each pause); `--live-model base` uses a bigger one.
- **The entry** is a box you can click into and fix: backspace, retype,
  delete. Speech that arrives while you type is added to the end without
  moving your cursor. While your cursor is in the box the quiet minute
  waits. **Send it** sends exactly what's in the box. The local log keeps
  what was actually heard as well, under `spoken`.
- **The Keeper's reply** is shown in full under the entry, and again under
  that entry in the list below. They stay: the answer is written into the
  local log beside the entry it answers, so a restart brings back the day's
  exchanges rather than a list of entries with nothing under them.
- **Delete** on any entry in the list takes it back out of the journal — the
  Keeper's answer to it goes too, since a reply left behind would hang under
  nothing. It asks first: pressed once it becomes "Delete it?", and only the
  second press sends. The row only leaves once the server says the card is
  really gone; refused — a card saved more than a day ago is locked — it stays
  put and says why. Entries from before the ear began keeping track of which
  card each one became can't be deleted from here, and say so instead of
  pretending: they're still in the journal, where they can be deleted.
- **Read replies aloud: on/off** — off, the reply plays on screen only and
  the ear keeps listening (it's only deaf while it talks). It stays as you
  left it after a restart. `--speech-rate 200` changes how fast the voice
  speaks, and the words on screen keep the same pace.
- **The minimizer** in the top right corner — a small bar, like a window's
  own minimize button — drops the whole thing to a bar at the bottom of the
  screen (Esc and Cmd-W do too). The bar says what the ear is doing in one
  line and keeps showing the words as they arrive; **press it and the window
  comes back, full screen**. It stays a bar until you pull it up, whatever
  the ear is doing — so minimizing is a way to keep it out of the way for
  good, not just for this entry. Pulled back up it behaves as before, putting
  itself away once things have been quiet for a while.
- **Pause** stops recording. The window comes up for a moment when it does,
  so **Resume** can be reached, and says so in the log — a pause outlives a
  restart, so an ear that comes back at login recording nothing says why.

Without `pywebview` the page opens in your browser when you start an entry
instead. The address is printed at start (`window: http://127.0.0.1:8765/?k=…`)
and works in any browser on the same machine; `--no-window` turns all of
this off.

Words in the box appear a stretch at a time, at each pause: the proper
transcript needs a finished stretch of speech. The sliding words come sooner.

## Always running

```
./venv/bin/python3 ear.py --url https://… --secret … --install
```

builds a small app, `~/Applications/The Ear.app`, and a macOS launch agent
(`~/Library/LaunchAgents/org.exocortex.ear.plist`) that opens it at login and
again if it ever stops; nothing to keep open. Any other options you pass
(`--voice`, `--light`, `--device`) are kept. What it is doing is in
`~/.local/share/exo-ear/ear.log`. `ear.py --uninstall` stops it and removes
both.

To update it later, from `tools/ear`:

```
git pull
./venv/bin/python3 ear.py --install
```

Typed with nothing else, `--install` keeps the url, secret and options the
installed ear already has. Pass any option to replace the old ones.

It is an app because of the microphone. macOS only asks "may this use the
microphone?" for an app; a script run in the background is never asked and
is handed silence instead (this is what happened on the first install). The
install compiles the app's tiny main program with the Mac's own compiler
(Apple's command line tools, the same ones that provide git). The
first time The Ear runs, macOS asks: allow it. Later it is under System
Settings > Privacy & Security > Microphone. If the ear is ever getting pure
silence it says so out loud, and the log says why.

## The light

`--light` takes a shell command run on every state change, with `{state}`
replaced by one of `listening`, `hearing`, `drafting`, `heard`, `thinking`,
`sent`, `saved`, `offline`, `paused`.

**A LIFX bulb** works over the local network, no account. With the Mac on
the same Wi-Fi as the bulbs:

```
./venv/bin/python3 lifx_light.py --list            # the bulbs and their names
./venv/bin/python3 lifx_light.py --label "Desk" hearing   # try one colour
./venv/bin/python3 ear.py --light './venv/bin/python3 lifx_light.py --label "Desk" {state}'
```

Dim warm white is listening, blue is hearing you, violet is transcribing,
green is sent, red is offline, and paused turns it off. The colours are at
the top of `lifx_light.py`. The bulb's address is remembered after the first
run; `--fresh` searches again if it moved.

Any other light is the same idea: on a Mac with a HomeKit bulb, one
Shortcut per state and `--light 'shortcuts run "Exo {state}"'`.

## How an entry ends

Talk with whatever pauses you like; they don't cut the entry. It ends one of
two ways:

- **You say "send it"** (or "that's it", "save it", "done" on its own). The
  entry is sent to the Keeper's open session, the light goes magenta while
  the Keeper thinks, then green, and the Keeper's reply is spoken. You can
  keep talking while it thinks. The reply is kept in the journal as the
  Keeper's card under yours. The ear is deaf while it talks, so its own voice
  never ends up in your journal. If the Keeper isn't awake or is mid-turn,
  the ear says so and the entry is still saved.
- **A minute goes by.** The entry is saved without a word and the light goes
  amber. `--draft-timeout 90` changes the minute; `--close-phrase "that'll do"`
  adds a phrase of your own.

The light is soft teal while an entry is open and waiting.

`--voice Ava` picks the Mac voice it answers in (`say -v '?'` lists them;
better ones download in System Settings under Accessibility, Spoken Content).

## Pausing

`touch ~/.local/share/exo-ear/paused` stops recording; remove the file to
resume. Useful for calls and visitors.

## Commands

A line starting with "hey exo" (Whisper also hears "hey echo", "okay X.O.")
is sent as a command and recorded with the tag `exo-command` too. Commands go
to the ear bot, which today only acknowledges them; the router that sends
them on (trigger words first, a model for the rest) is the next step, in
`routes/ear.py` `_route` and `_answer_command`.
