/**
 * earLogic.ts — the phone ear's sense of who she is talking to and when an
 * entry is finished. Pure: no microphone, no clock, no network; the page
 * (EarPage.tsx) feeds it what was heard and the time, and acts on what comes
 * back.
 *
 * It is the room ear's loop (tools/ear/ear.py, the Ear class) said again for
 * the phone, so the two behave alike:
 *
 *   journaling     what she says gathers into an entry until "send it" (sent,
 *                  and the Keeper answers) or a minute of quiet (saved,
 *                  nobody answers)
 *   a mode         "hi house" (or tapping House) and her words go to that
 *                  conversation instead; after its reply she has the mode's
 *                  follow-up time to say more without the wake phrase, then
 *                  it is journaling again. "thanks house" or "back to
 *                  journal" ends it early. A brief mode (House) hands the
 *                  time its reply is coming back to the journal and never
 *                  sends an entry left in silence; one that `stays` (Spark)
 *                  keeps that time too, and sends a silent entry marked so.
 *   "hey exo …"    a command, sent at once
 *
 * Two ways to talk:
 *
 *   hold           one press is one finished entry: letting go sends it, so
 *                  "send it" is never needed (and is trimmed if she says it)
 *   always on      the phone cuts her talk into utterances at the pauses, and
 *                  each one is fed in here exactly as the room ear feeds them
 *
 * The words themselves are read on the server with the room ear's own rules
 * (routes/ear_phone.py read_words): which mode a wake phrase names, whether
 * it closed with "send it", whether it was a goodbye. This file only keeps
 * the state and the timing.
 */

/** One utterance as the server read it (routes/ear_phone.py read_words). */
export interface Heard {
  text: string;
  /** false for a cough or "thanks for watching": not an entry */
  worth: boolean;
  /** 'note', 'command', or a mode's kind ('house') when it opened with its wake phrase */
  kind: string;
  /** the words with any wake phrase taken off the front */
  words: string;
  /** whether `words` ended with a close phrase ("send it") */
  closes: boolean;
  /** `words` before the close phrase (all of them when it didn't close) */
  before: string;
  /** the modes the whole utterance ends: its goodbye ("thanks house"), or all of them for "back to journal" */
  exits: string[];
}

export interface ModeInfo {
  kind: string;
  label: string;
  /** seconds she can keep talking to the mode after its reply, no wake phrase needed */
  follow_up: number;
  /** the whole window is the mode's: talk while its reply is coming is for it too */
  stays?: boolean;
  /** an entry left in silence is still sent, marked as closed by silence */
  send_on_silence?: boolean;
  /** seconds to wait for its reply before saying it is late */
  wait?: number;
}

export type ClosedBy = 'command' | 'silence' | null;

/** One finished entry to send, in /api/ear/phone/send's shape. */
export interface Send {
  text: string;
  kind: string;
  closedBy: ClosedBy;
}

/** What the page should do: send an entry, say a short notice, or show a change. */
export type EarEvent =
  | { type: 'send'; send: Send }
  | { type: 'notice'; text: string }
  | { type: 'dropped'; text: string; mode: string }
  | { type: 'entered'; mode: string }
  | { type: 'left'; why: string };

export interface EarState {
  /** the mode she is talking to, or null for the journal */
  mode: string | null;
  /** a mode entry is open: woken, not yet sent */
  modeOpen: boolean;
  modeLast: number;
  modeDraft: string[];
  modeDraftLast: number;
  /** after a mode's reply: listening for the mode until this time */
  followUpUntil: number | null;
  /** a mode entry was sent; the follow-up starts when its reply is done */
  followUpOwed: boolean;
  /** the journal entry being spoken (always on) */
  draft: string[];
  draftLast: number;
}

export const initialEar: EarState = {
  mode: null,
  modeOpen: false,
  modeLast: 0,
  modeDraft: [],
  modeDraftLast: 0,
  followUpUntil: null,
  followUpOwed: false,
  draft: [],
  draftLast: 0,
};

export interface Step {
  state: EarState;
  events: EarEvent[];
}

const NOTHING_TO_SEND = 'Nothing to send.';

function modeOf(kind: string | null, modes: ModeInfo[]): ModeInfo | undefined {
  return modes.find((mode) => mode.kind === kind);
}

function isMode(kind: string, modes: ModeInfo[]): boolean {
  return modeOf(kind, modes) !== undefined;
}

/** Whether what she says now is for the mode: while its entry is open, and
 * in the follow-up after its reply. Between sending and the reply being
 * done it isn't for a brief mode (House) — then it's a journal thought, as
 * on the room ear — but it is for a mode that stays (Spark). */
export function listeningForMode(state: EarState, modes: ModeInfo[]): boolean {
  if (state.mode === null) return false;
  return Boolean(modeOf(state.mode, modes)?.stays) || state.modeOpen || state.followUpUntil !== null;
}

/** Switch into a mode (or open a new entry for the one she's already in). */
function enterMode(state: EarState, kind: string, now: number, events: EarEvent[]): EarState {
  if (state.mode !== kind) events.push({ type: 'entered', mode: kind });
  return { ...state, mode: kind, modeOpen: true, modeLast: now, followUpUntil: null };
}

/** Back to journaling; whatever was in the mode's draft is let go. */
function leaveMode(state: EarState, why: string, events: EarEvent[]): EarState {
  events.push({ type: 'left', why });
  return { ...state, mode: null, modeOpen: false, modeDraft: [], followUpUntil: null, followUpOwed: false };
}

/** Send a mode entry: the mode closes, and its follow-up is owed. */
function sendToMode(state: EarState, text: string, events: EarEvent[]): EarState {
  events.push({ type: 'send', send: { text, kind: state.mode as string, closedBy: 'command' } });
  return { ...state, modeOpen: false, modeDraft: [], followUpOwed: true };
}

/** Her words for the mode while always on: they gather until "send it". */
function feedMode(state: EarState, heard: Pick<Heard, 'before' | 'closes'>, now: number, events: EarEvent[]): EarState {
  let next: EarState = { ...state, modeOpen: true, modeLast: now, followUpUntil: null };
  if (heard.before) next = { ...next, modeDraft: [...next.modeDraft, heard.before], modeDraftLast: now };
  if (!heard.closes) return next;
  const text = next.modeDraft.join(' ').trim();
  if (!text) {
    events.push({ type: 'notice', text: NOTHING_TO_SEND });
    return { ...next, modeOpen: false, followUpOwed: true };
  }
  return sendToMode(next, text, events);
}

/** One utterance, heard while always on. Mirrors Ear.handle_utterance. */
export function heardOpen(state: EarState, heard: Heard, now: number, modes: ModeInfo[]): Step {
  const events: EarEvent[] = [];
  if (!heard.worth) return { state, events };
  // A mode's wake phrase switches to it; while a mode is on, everything but
  // a "hey exo" command is for it, and its goodbye ends it.
  if (isMode(heard.kind, modes)) {
    const opened = enterMode(state, heard.kind, now, events);
    return { state: feedMode(opened, heard, now, events), events };
  }
  if (state.mode !== null && heard.kind !== 'command') {
    if (heard.exits.includes(state.mode)) return { state: leaveMode(state, 'she said goodbye', events), events };
    if (listeningForMode(state, modes)) return { state: feedMode(state, heard, now, events), events };
  }
  if (heard.kind === 'command') {
    events.push({ type: 'send', send: { text: heard.words, kind: 'command', closedBy: null } });
    return { state, events };
  }
  // A journal thought: it joins the entry being spoken.
  const draft = heard.before ? [...state.draft, heard.before] : state.draft;
  let next: EarState = { ...state, draft, draftLast: now };
  if (heard.closes) {
    const text = draft.join(' ').trim();
    if (text) events.push({ type: 'send', send: { text, kind: 'note', closedBy: 'command' } });
    else events.push({ type: 'notice', text: NOTHING_TO_SEND });
    next = { ...next, draft: [] };
  }
  return { state: next, events };
}

/** One press of the button, let go: a finished entry, sent at once. */
export function heardHold(state: EarState, heard: Heard, now: number, modes: ModeInfo[]): Step {
  const events: EarEvent[] = [];
  if (!heard.worth) return { state, events };
  // "Hi house, dim the lamp": into the mode, and the request sent. "Hi
  // house" alone just switches, so the next press goes to the house.
  if (isMode(heard.kind, modes)) {
    const opened = enterMode(state, heard.kind, now, events);
    if (!heard.before) return { state: opened, events };
    return { state: sendToMode(opened, heard.before, events), events };
  }
  if (state.mode !== null && heard.kind !== 'command') {
    if (heard.exits.includes(state.mode)) return { state: leaveMode(state, 'she said goodbye', events), events };
    if (listeningForMode(state, modes)) {
      if (!heard.before) return { state, events };
      return { state: sendToMode({ ...state, modeOpen: true }, heard.before, events), events };
    }
  }
  if (heard.kind === 'command') {
    events.push({ type: 'send', send: { text: heard.words, kind: 'command', closedBy: null } });
    return { state, events };
  }
  // A journal entry. Anything still gathering from listening always on
  // goes first, so the two become one entry.
  const text = [...state.draft, heard.before].join(' ').trim();
  if (!text) {
    events.push({ type: 'notice', text: NOTHING_TO_SEND });
    return { state, events };
  }
  events.push({ type: 'send', send: { text, kind: 'note', closedBy: 'command' } });
  return { state: { ...state, draft: [] }, events };
}

/** She tapped who to talk to: a mode, or null for the journal. */
export function choose(state: EarState, kind: string | null, now: number): Step {
  const events: EarEvent[] = [];
  if (kind === null) {
    if (state.mode === null) return { state, events };
    return { state: leaveMode(state, 'she chose the journal', events), events };
  }
  return { state: enterMode(state, kind, now, events), events };
}

/** A mode's reply has been read out (or shown): the follow-up starts now. */
export function replyDone(state: EarState, now: number, modes: ModeInfo[]): EarState {
  if (!state.followUpOwed || state.mode === null) return state;
  return { ...state, followUpOwed: false, followUpUntil: now + (modeOf(state.mode, modes)?.follow_up ?? 20) };
}

/**
 * About once a second: has silence closed the journal entry, and is a mode's
 * conversation over? Mirrors Ear.tick / tick_mode. `awaiting` is whether a
 * mode's reply is still on its way (the follow-up can't end while it is).
 */
export function tick(state: EarState, now: number, timeoutSeconds: number, awaiting: boolean, modes: ModeInfo[]): Step {
  const events: EarEvent[] = [];
  let next = state;
  if (next.draft.length && now - next.draftLast >= timeoutSeconds) {
    events.push({ type: 'send', send: { text: next.draft.join(' ').trim(), kind: 'note', closedBy: 'silence' } });
    next = { ...next, draft: [] };
  }
  if (next.mode !== null) {
    const mode = modeOf(next.mode, modes);
    if (next.modeDraft.length && now - next.modeDraftLast >= timeoutSeconds) {
      // A mode's entry left in silence: Spark's is still sent, marked so;
      // House's is not (lights shouldn't change unasked).
      if (mode?.send_on_silence) {
        events.push({ type: 'send', send: { text: next.modeDraft.join(' ').trim(), kind: next.mode, closedBy: 'silence' } });
        next = { ...next, modeOpen: false, modeDraft: [], followUpOwed: true };
      } else {
        events.push({ type: 'dropped', text: next.modeDraft.join(' '), mode: next.mode });
        next = leaveMode(next, 'an entry left in silence is not sent', events);
      }
    } else if (next.modeOpen && !next.modeDraft.length && now - next.modeLast >= timeoutSeconds) {
      // Woken and nothing said: a brief mode ends; one that stays listens
      // out its window, counted from when she woke it.
      if (mode?.stays) next = { ...next, modeOpen: false, followUpUntil: next.modeLast + mode.follow_up };
      else next = leaveMode(next, 'woken, then nothing said', events);
    } else if (next.followUpUntil !== null && now >= next.followUpUntil && !next.modeOpen && !awaiting) {
      next = leaveMode(next, 'quiet after the reply', events);
    }
  }
  return { state: next, events };
}

/** The Send button under the entry being spoken: close it as "send it" would. */
export function sendNow(state: EarState, modes: ModeInfo[]): Step {
  const events: EarEvent[] = [];
  if (listeningForMode(state, modes) && state.modeDraft.length) {
    return { state: sendToMode(state, state.modeDraft.join(' ').trim(), events), events };
  }
  if (!state.draft.length) return { state, events };
  events.push({ type: 'send', send: { text: state.draft.join(' ').trim(), kind: 'note', closedBy: 'command' } });
  return { state: { ...state, draft: [] }, events };
}
