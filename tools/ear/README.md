# The ear

An always-on listener for a machine in the room. It hears you talk, transcribes
the words on that machine (nothing leaves it but text), and sends each thought
to your exocortex, where it becomes a journal card in your voice. Say
**"hey exo, …"** and it's recorded as a command instead. The Keeper answers
your entries out loud in a voice of its own, made on this machine; the ear
itself speaks only in soft sounds.

Pieces: `ear.py` (the loop), `segmenter.py` (when speech starts and stops),
`draft.py` (when an entry is done), `wake.py` (the "hey exo" test), `modes.py`
(talking to the house instead of the journal), `window.py`
and `window.html` (the live page), `popup.py` (that page in a window, popping
up when you talk), `sounds.py` (the ear's chimes), and `voice/` (the Keeper's
voice, in its own venv). The server side is `routes/ear.py`.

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
That is the backup. With the voice's venv set up (`sh voice/setup.sh`) on an
Apple-chip Mac, the ear hears with **Parakeet** instead: more accurate, and
fast enough to write the words as you say them (a 2.5 GB download, once).
`--hearing whisper` goes back.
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

## What it refuses to write down

Whisper was trained largely on subtitles, so a quiet room doesn't decode to
nothing — it decodes to the way a video ends. Left alone the ear writes
"Thanks for watching. I will see you next time." into your journal, and a
cough comes back honestly transcribed as "Cough, cough, cough." About a third
of everything saved was this before it was dealt with.

It isn't a confidence problem, which is why the model's own "was there speech
here?" score doesn't catch it: Whisper is not unsure when it does this, it is
confidently wrong. So the ear looks for the two things such a transcript has
that a real one doesn't:

- **every sentence is filler or a known sign-off** — "Oh", "Yeah ah",
  "Cough, cough, cough.", "Well, that's it for today. Thanks for watching."
- **one short sentence on a loop** — "Bye. Bye. Bye. Bye. Bye." Real speech
  doesn't say a three-word sentence five times; a model that has run out of
  audio does, every time.

**The rule is deliberately one-sided.** Nothing is dropped unless the *whole*
of it says nothing — one real sentence anywhere keeps the lot. A cough left in
your journal is noise you can see and delete; a real thought dropped is gone
and you'd never know it had been there. So "Thank you for sorting the lease
out" and "Bye for now, I'll write more tomorrow" are kept, sign-off words and
all.

## Keeping the sound

The transcript is a guess. The recording isn't — so by default the ear keeps
the sound of what you actually said, one file per finished entry:

```
~/.local/share/exo-ear/audio/2026-12-30/14-05-09.m4a
```

The entry's line in `heard.jsonl` names its file, so a word the ear got wrong
can always be checked against what you said, and a cough it claimed to hear
can be settled either way. Only the utterances that became the entry are
kept — anything the rules above threw away is not recorded, and neither is a
"hey exo" command, which belongs to no entry.

It's written as a wav and then squeezed with the Mac's own `afconvert`, which
is about a twelfth the size with speech still clear: roughly **180KB a
minute** of actual talking, so a quarter-hour a day is about 2.5MB a day. If
`afconvert` isn't there or refuses, the wav stays and the log says so — it
never silently fills the disk twelve times faster.

`--no-audio` turns it off.

## The window

While the ear runs it serves one page, on this machine only, that shows what
it is doing. With `pywebview` installed (it is in `requirements.txt`) the
page **comes up when you start talking** and puts itself away about twenty
seconds after things settle. It comes up without taking the keyboard from
whatever you're typing in; **click into it** to type there. It shows on every
desktop and over apps in full screen.

**It comes up in one of two sizes, and it works out which from whether you're
at the keyboard**:

- **Little** — a panel about a third the width of the screen, off the right
  edge and centred down it, so it sits beside what you're working in. This is
  what you get while you're using the Mac.
- **Big** — the whole screen, the across-the-room view, so the state colour
  is readable from bed. This is what you get when you've been **away from the
  keyboard for three minutes or more**.

Talking isn't touching: speech is not a keyboard or mouse event, so narrating
from the other side of the room keeps you counted as away, which is the point.
Change the three minutes with `--big-after <seconds>`.

The size is settled the moment the window appears and is **not** re-judged
while it's up — a window that resized itself mid-reply would be horrible.
There's one exception, in one direction only: **the big view drops to the
little panel the moment you touch the keyboard**, because full screen is in
the way once you start typing. Little never grows on its own.

- **The background** lights up with the ear's state, strongly enough to see
  from bed: a steady glow from the top edge while it listens, a stronger
  blue one while it hears you, teal while an entry is open, magenta while
  the Keeper thinks, green when sent, amber when saved quietly. It fades,
  never flashes. The cards stay plain. Same colours as the bulb.
- **A soft wave** behind the cards follows whoever is talking: your voice
  while you speak, the Keeper's while it answers, a still line between.
  With "reduce motion" on (System Settings > Accessibility > Display) it is
  off.
- **The words** land in the box as you speak, faint until they are settled,
  and the box grows with them. In the big view they also appear one at a time
  in the middle of the screen and slide left. The
  words so far are heard afresh a few times a second, so an earlier one can
  still change; at each pause they settle. `--no-live-words` turns that off
  (words then come at each pause).
- **The entry** is a box you can click into and fix: backspace, retype,
  delete. Speech that arrives while you type is added to the end without
  moving your cursor. While your cursor is in the box the quiet minute
  waits. **Send it** sends exactly what's in the box. The local log keeps
  what was actually heard as well, under `spoken`.
- **When the Keeper answers**, its words come up in the middle of the window
  and light one by one as they are spoken. Click to put them aside; otherwise
  they go a few seconds after the last word, or when you start talking.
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
- **Read replies aloud: on/off** — off, the reply plays on screen only, the
  sounds are quiet too, and the ear keeps listening (it's only deaf while
  the Keeper talks). It stays as you left it after a restart. The words on
  screen always keep the voice's pace.
- **The ear's own words** ("Nothing to send.", "Saved. The Keeper is
  busy…") show under the state line, with a sound, instead of being said.
- **Pause** stops recording. The window comes up for a moment when it does,
  so **Resume** can be reached, and says so in the log — a pause outlives a
  restart, so an ear that comes back at login recording nothing says why.

### Opening it, putting it away

Three ways it can be, and one rule between them: **what the ear opened it
closes again once things go quiet, and what you opened stays until you put it
away.**

- **The red button** puts the window away (Esc, Cmd-W and Cmd-Q do too).
  The ear keeps listening. Nothing is left on screen. Not for
  good: the next entry pops it up again, which is how talking brings it back.
  Put away part-way through an entry it stays away for the rest of that one,
  so it never springs back a moment after you dismissed it.
- **The yellow button** minimizes it into the Dock; click it there to bring
  it back. Talking brings it back too, once the entry you minimized it on is
  finished.
- **Drag it by the title bar, or by an edge to resize it**, and it comes back
  there next time. Until you move it, it sits on the right of the screen.
- **The size button**, in the corner of the page, swaps between the little panel and the
  whole screen by hand. A size you pick yourself is yours to keep — the rule
  that shrinks the big view when you touch the keyboard leaves it alone —
  until the window goes away and the next one works the size out afresh.
- **The ear's dot in the Mac's menu bar** is what opens it when nothing is
  happening — one click opens the window, the next puts it away, and its
  colour is what the ear is doing. Its **Dock icon** opens it too.
- **Opened by hand** — from the menu bar or the opener app — it comes up
  little, because asking for it means you're right there, and it stays until
  you put it away. You asked for it open, so the ear doesn't take it away
  while you're reading.

**"Open The Ear"**, installed in `~/Applications` beside the ear itself, is a
little app that holds the window, which is why the window has an icon of its
own in the Dock. **To keep it there, right-click the icon > Options > Keep in
Dock**, or drag the app into the sidebar of a Finder window, and press it
whenever you want the page.

It exists because pressing the ear's *own* app does nothing: the ear is
already running (launchd keeps it so), it has no Dock icon, and it has no
window for macOS to bring forward. Opening it a second time would only give
you two ears fighting over the microphone and over port 8765. So the opener
doesn't launch anything — it asks the ear that's already there to put its
window up, through the page's `open-window` door. If no ear answers, *then*
it starts one.

Without `pywebview` the page opens in your browser when you start an entry
instead. The address is printed at start (`window: http://127.0.0.1:8765/?k=…`)
and works in any browser on the same machine; `--no-window` turns all of
this off.

Words in the box appear a stretch at a time, at each pause: the proper
transcript needs a finished stretch of speech. The sliding words come sooner.

## The Exocortex app

When you ask to see something ("pull up my coding sessions"), or click a
notice on the ear's page, the page opens in **Exocortex**, an app of its own
with its own icon in the Dock, not in a browser tab. `ear.py --install` puts it
in `~/Applications` beside The Ear. Right-click its Dock icon > Options > Keep
in Dock to keep it there.

- **Sign in once.** It remembers you: the login lasts 90 days and renews
  every time you use it.
- **One window.** A new page replaces the one showing; back and forward work.
  A link that would open a new tab opens in your browser instead.
- **Closing it quits it**, which frees its memory. The next pulled-up page
  starts it again.
- If it isn't installed, or won't start, pages open in your browser as before,
  and `ear.log` says why.

On Linux (no ear needed), from the repo:

```
python3 tools/ear/desktop.py --install --url https://your-box.your-tailnet.ts.net
```

then open "Exocortex" from the app grid. `--uninstall` takes it out again.
What it is doing is in `~/.local/share/exo-desktop/desktop.log`.

## The Keeper's voice

The Keeper reads its replies in a voice of its own, designed from a
description (a young man, smooth, calm and dry; the words are in
`voice/voices.json`) and made on this Mac by an open model, Qwen3-TTS,
through `mlx-audio`. Nothing is sent anywhere. It needs an Apple-silicon
Mac and lives in its own venv, because it needs a newer Python than the
ear's. From `tools/ear`, one line at a time:

```
sh voice/setup.sh
voice/venv/bin/python3 voice/check.py
voice/venv/bin/python3 voice/design.py
./venv/bin/python3 ear.py --install
```

1. **setup** makes `voice/venv` (with `uv`; if it isn't installed, it prints
   the one line that installs it).
2. **check** prints the chip, memory and Python and times one sentence:
   designed, then cloned. The models download the first time (a few GB).
   If a sentence takes more than a few seconds to clone, the voice will lag.
3. **design** makes four voices from the description, plays each, and asks
   which to keep (r makes four more). On a Mac with 8 GB it warns first:
   stop the ear for this step (`./venv/bin/python3 ear.py --uninstall`).
   The one you keep is saved as `~/.local/share/exo-ear/voice/keeper.wav`;
   every reply is cloned from it, so the voice stays the same. Run design
   again any time to replace it.
4. **reinstall** and the ear starts the voice server beside itself
   (`ear.log` says `keeper voice: started …`).

If the voice can't answer (not set up, still loading, slower than 20
seconds, or it fails), the reply is read by the Mac voice instead and the log
says why. `--keeper-voice Daniel` picks that Mac voice; `--voice-timeout 20`
waits longer; `--no-neural-voice` turns the designed voice off.

## Sounds

The ear has no voice of its own. It makes small, quiet sounds, made on the
Mac the first time (nothing downloaded):

- a **listening chime** when it's working and ready: when it starts, when
  you resume it from a pause, and after a reply finishes (never twice
  within ten seconds);
- a **blip** when it starts hearing you;
- a **thinking chime**, once, when an entry goes to the Keeper;
- a **done sound**: a falling pair when sent, a single low note when saved
  quietly;
- a **notice tap** when there's something to read on the screen, or the
  server can't be reached.

The "Read replies aloud" switch silences them too; `--no-sounds` turns
them off for good. One more, the **error sound** (three low falling notes),
plays when something is wrong that you have to fix, like the Mac not
allowing the microphone; it plays even with the switch off, and the
problem stays written on the screen in red until something else happens.

## Always running

```
./venv/bin/python3 ear.py --url https://… --secret … --install
```

builds a small app, `~/Applications/The Ear.app`, and a macOS launch agent
(`~/Library/LaunchAgents/org.exocortex.ear.plist`) that opens it at login and
again if it ever stops; nothing to keep open. Any other options you pass
(`--voice`, `--light`, `--device`, `--no-sounds`, `--keeper-voice`) are kept. What it is doing is in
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
`sent`, `saved`, `offline`, `paused`, `house`, `spark`.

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
  entry is sent to the Keeper's open session, the thinking chime plays and
  the light goes magenta while the Keeper thinks, then green, and the
  Keeper's reply is spoken in its voice. You can keep talking while it
  thinks. The reply is kept in the journal as the Keeper's card under
  yours. The ear is deaf while the Keeper talks, so that voice never ends
  up in your journal. If the Keeper isn't awake or is mid-turn, the notice
  tap plays, the screen says so, and the entry is still saved.
- **A minute goes by.** The entry is saved without a word and the light goes
  amber. `--draft-timeout 90` changes the minute; `--close-phrase "that'll do"`
  adds a phrase of your own.

The light is soft teal while an entry is open and waiting.

`--voice Ava` picks the Mac voice the Keeper falls back to when its own
voice can't answer, unless `--keeper-voice` names another (`say -v '?'` lists them; better ones download in System Settings
under Accessibility, Spoken Content).

## Talking to the house

Say **"hi house"** (or "hello house") and the ear stops journaling and talks
to the house, the home fairy that keeps the lights. The house cue plays (three
low rising notes), and the window says **Talking to the house**.

- Say what you want, with any pauses: "hi house, dim the lamp… and make it
  warm". Then **"send it"**, the same as for an entry. The whole thing goes
  to the house.
- House answers in a voice of its own. Anything you say after "send it" and
  before House has finished answering goes to the journal, as usual. After it
  finishes, the ear **listens for the house for 20 seconds**: just talk, no need to say "hi house" again,
  and finish with "send it".
- Twenty seconds of quiet and it's back to journaling (the listening chime
  plays). **"Thanks house"**, "bye house" or **"back to journal"** goes back
  at once. So does saying it any other way: House understands, says goodbye,
  and the ear switches back.
- Nothing you say to the house goes in the journal. It's in the house's own
  chat in the Observatory, and in `heard.jsonl` on this Mac.
- A house request left without "send it" for a minute is **not** sent, so the
  lights never change on their own. The notice tap plays, and the ear goes
  back to journaling.

House's voice is designed like the Keeper's. Until you do this, it speaks in
the Mac voice Moira (`--house-voice` picks another):

```
voice/venv/bin/python3 voice/design.py --voice house
```

Then reinstall (`./venv/bin/python3 ear.py --install`).

## Coding mode: talking to Spark

Say **"hey Spark"** and the ear talks to Spark, your build partner, which
passes what you say on to the coding sessions (it never builds anything
itself). A bright rising cue plays, the window turns yellow-green and says
**Talking to Spark**.

- It works like the house, with "send it" at the end of each thing you say,
  but it **stays for an hour**. Everything you say in that hour is Spark's,
  even while Spark is still answering the last thing. If Spark is busy, it
  gets your words as soon as it can.
- The hour starts again after every reply. An hour of quiet and it's back
  to journaling.
- **"Back to journaling"** (or "back to journal", "journal mode", "thanks
  Spark") goes back at once. So does saying it any other way: Spark
  understands, says goodbye, and the ear switches back.
- Something left without "send it" for a minute **still goes** to Spark,
  which is told you didn't say "send it". Its answer is shown in the
  window, not read out.
- Nothing you say to Spark goes in the journal. It's in Spark's own chat in
  the Observatory, word for word.

Spark's voice is designed like House's. Until you do this, it speaks in the
Mac voice Karen (`--spark-voice` picks another):

```
voice/venv/bin/python3 voice/design.py --voice spark
```

Then reinstall (`./venv/bin/python3 ear.py --install`).

## Pausing

`touch ~/.local/share/exo-ear/paused` stops recording; remove the file to
resume. Useful for calls and visitors.

## Commands

A line starting with "hey exo" (Whisper also hears "hey echo", "okay X.O.")
is sent as a command and recorded with the tag `exo-command` too. Commands go
to the ear bot, which today only acknowledges them (the sent sound plays and
its answer shows on the screen); the router that sends
them on (trigger words first, a model for the rest) is the next step, in
`routes/ear.py` `_route` and `_answer_command`.
