// The phone ear's rules, played through as she'd use them: a conversation
// with a mode by holding the button, and journaling with it always on.
import { describe, expect, it } from 'vitest';
import { heardHold, heardOpen, initialEar, replyDone, tick } from './earLogic';
import type { EarEvent, EarState, Heard } from './earLogic';

const MODES = [
  { kind: 'house', label: 'House', follow_up: 20 },
  { kind: 'spark', label: 'Spark', follow_up: 3600, stays: true, send_on_silence: true, wait: 600 },
];

function said(text: string, extra: Partial<Heard> = {}): Heard {
  return { text, worth: true, kind: 'note', words: text, closes: false, before: text, exits: [], ...extra };
}

const sends = (events: EarEvent[]) => events.flatMap((e) => (e.type === 'send' ? [e.send] : []));

describe('holding the button', () => {
  it('talks to the house, keeps listening for it after the reply, then goes back to the journal', () => {
    let state: EarState = initialEar;
    let step = heardHold(state, said('Hi house, dim the lamp.', { kind: 'house', words: 'dim the lamp.', before: 'dim the lamp.' }), 0, MODES);
    expect(sends(step.events)).toEqual([{ text: 'dim the lamp.', kind: 'house', closedBy: 'command' }]);
    state = step.state;

    // Said before the reply is done: a journal thought, not the house's.
    step = heardHold(state, said('Note to self.'), 1, MODES);
    expect(sends(step.events)[0].kind).toBe('note');
    state = replyDone(step.state, 2, MODES);

    // In the follow-up, no wake phrase is needed; "send it" is trimmed.
    step = heardHold(state, said('Now off, send it.', { closes: true, before: 'Now off' }), 5, MODES);
    expect(sends(step.events)).toEqual([{ text: 'Now off', kind: 'house', closedBy: 'command' }]);
    state = replyDone(step.state, 6, MODES);

    step = tick(state, 27, 60, false, MODES);
    expect(step.state.mode).toBeNull();
    expect(step.events).toContainEqual({ type: 'left', why: 'quiet after the reply' });
  });

  it('sends each press as one entry the Keeper answers, and skips a cough', () => {
    expect(heardHold(initialEar, said('Cough.', { worth: false }), 0, MODES).events).toEqual([]);
    const step = heardHold(initialEar, said('The gate is fixed.'), 0, MODES);
    expect(sends(step.events)).toEqual([{ text: 'The gate is fixed.', kind: 'note', closedBy: 'command' }]);
  });
});

describe('always on', () => {
  it('gathers a journal entry across pauses, sends it on "send it", and saves it quietly after a minute', () => {
    let step = heardOpen(initialEar, said('I fixed the gate.'), 0, MODES);
    step = heardOpen(step.state, said('It took all morning, send it.', { closes: true, before: 'It took all morning' }), 10, MODES);
    expect(sends(step.events)).toEqual([{ text: 'I fixed the gate. It took all morning', kind: 'note', closedBy: 'command' }]);

    step = heardOpen(step.state, said('One more thought.'), 20, MODES);
    expect(tick(step.state, 70, 60, false, MODES).events).toEqual([]);
    expect(sends(tick(step.state, 80, 60, false, MODES).events)).toEqual([{ text: 'One more thought.', kind: 'note', closedBy: 'silence' }]);
  });

  it('never sends a house request left in silence, and goes back to the journal', () => {
    const step = heardOpen(initialEar, said('Hi house, turn the', { kind: 'house', words: 'turn the', before: 'turn the' }), 0, MODES);
    const quiet = tick(step.state, 61, 60, false, MODES);
    expect(sends(quiet.events)).toEqual([]);
    expect(quiet.events[0]).toEqual({ type: 'dropped', text: 'turn the', mode: 'house' });
    expect(quiet.state.mode).toBeNull();
  });

  it('keeps Spark for its hour: talk while it answers is for Spark, a silent entry still goes, and "back to journal" ends it', () => {
    let step = heardOpen(initialEar, said('Hey Spark, the ear page', { kind: 'spark', words: 'the ear page', before: 'the ear page' }), 0, MODES);
    step = heardOpen(step.state, said('needs a bigger button, send it.', { closes: true, before: 'needs a bigger button' }), 5, MODES);
    expect(sends(step.events)).toEqual([{ text: 'the ear page needs a bigger button', kind: 'spark', closedBy: 'command' }]);

    // Its reply hasn't come yet, and still this is Spark's, not the journal's.
    step = heardOpen(step.state, said('and a darker ring'), 10, MODES);
    const quiet = tick(step.state, 71, 60, true, MODES);
    expect(sends(quiet.events)).toEqual([{ text: 'and a darker ring', kind: 'spark', closedBy: 'silence' }]);
    expect(quiet.state.mode).toBe('spark');

    const back = heardOpen(quiet.state, said('Back to journaling.', { exits: ['house', 'spark'] }), 80, MODES);
    expect(back.state.mode).toBeNull();
  });
});

