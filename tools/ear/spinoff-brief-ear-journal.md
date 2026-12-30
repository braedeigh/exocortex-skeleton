# Spinoff: Choose what reaches the journal, and stop auto-recording the Keeper

## The task

The owner, verbatim:

> "figure out how to change the recording into the journal. i just want certain
> things to go into the journal and i don't want keeper responses auto recorded
> into the journal"

Two changes, and they are not the same size.

**1. Not everything spoken should become a journal card.** Today every finished
entry does, unconditionally. She wants a say in which ones. *What the rule should
be is not decided* — that is the main thing to work out with her, and it is why
this went to a planning session rather than straight to a build.

**2. The Keeper's replies should not be auto-recorded into the journal.** This
one she has already decided: she said she doesn't want it. The question is only
what replaces it — dropped entirely, kept somewhere that isn't the journal, or
recorded only when she asks.

Treat (2) as settled in intent and (1) as genuinely open.

## Where to look

- routes/ear.py — the server door; both places a card is minted (see summary)
- tools/stream/stream.py:744-760 — record(), which mints every card
- tools/ear/ear.py — the listener that sends entries and polls for the reply
- tests/test_ear.py — the listener tests AND the route tests both live here
- tools/ear/README.md — the user-facing guide; it describes today's behaviour
- tools/ear/CLAUDE.md — notes for a session on the listening Mac

## Sender's summary (UNVERIFIED — re-verify against the code)

**Where her words become a journal card.** `routes/ear.py`, in the
`/api/ear/heard` handler: `stream.record(who="B", body=body, tags=tags, ...)`
around line 234. It runs for every POST, before any routing decision, so there
is currently no path by which a finished entry does *not* become a card. That
single unconditional call is the thing part (1) has to grow a condition around.

**Where the Keeper's reply becomes a journal card.** `_record_reply()` around
line 208 does `stream.record(who="K", body=reply, reply_to=answering, ...)`.
It has exactly one caller, around line 264, in the `/api/ear/reply` handler.

**An inconsistency worth confirming before designing around it.** There appear
to be two reply paths, and only one records. When the Keeper answers slowly the
listener polls `/api/ear/reply`, which calls `_record_reply` — a K card. When
the server answers immediately (the `else: answer["reply"] = what` branch in the
heard handler, around line 246) no `_record_reply` call appears on that path. If
that reading is right, Keeper replies are already landing in the journal only
*sometimes*, depending on timing. Worth checking first: it may mean the owner
has been seeing inconsistent behaviour, and it changes what "stop recording
them" has to touch.

**Levers that already exist** — offered as raw material, not as a recommendation:

- `closed_by` already distinguishes `"command"` (she said "send it", wants a
  spoken reply) from `"silence"` (a minute passed, saved quietly). That is an
  existing, zero-cost signal of intent and the obvious first candidate, but note
  it currently means "do I want an answer", not "do I want this kept" — reusing
  it merges two different questions, which may or may not be what she wants.
- `_route(kind, closed_by)` around line 123 is already the routing table, and
  its docstring says a classifier is the intended next step there.
- Cards are tagged `voice` and `via:<device>`, so journal-side filtering by tag
  is possible without changing capture at all.
- `/api/ear/delete` already exists — she can take an entry back out from the
  listening page. Capture-then-delete is a real alternative to deciding up front.

**The safety net, which should shape how bold this can be.** Nothing is lost by
not reaching the journal. The listener keeps every transcript locally in
`~/.local/share/exo-ear/heard.jsonl`, and as of 2026-12-30 it also keeps the
**audio** of each finished entry under `~/.local/share/exo-ear/audio/<date>/`,
named on the entry's line in that log. So "didn't make the journal" is not
"gone" — it is "on the Mac, not in the diary". That distinction is worth putting
to her explicitly; she may be happier with an aggressive filter once she knows
the recording survives it.

**A related thing that is already done, so don't redo it.** On 2026-12-30 the
listener stopped writing down an empty room: `worth_keeping` in `tools/ear/ear.py`
now drops Whisper's subtitle hallucinations and coughs before they are ever
sent. That is about junk, not about choice, and it is orthogonal to this task —
but it means roughly a third of what used to reach the journal already doesn't,
so measure the current rate before assuming the problem is as large as it was.

**Questions that are hers, not yours.** What counts as "certain things" is a
product decision about her own diary, and the planning session should put real
options to her rather than pick one. Where do Keeper replies go if not the
journal — nowhere, the local log, a non-journal card? Should a reply ever be
keepable on purpose? Does a filtered-out entry stay visible in the ear's own
window, and for how long?

## Result

<!-- One line at the end — the outcome, plainly. -->
