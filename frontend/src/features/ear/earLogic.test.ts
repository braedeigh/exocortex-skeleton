// The phone ear's rules, played through as she'd use them: a conversation
// with a mode by holding the button, and journaling with it always on.
import { describe, expect, it } from 'vitest';
import { heardHold, heardOpen, initialEar, replyDone, tick } from './earLogic';
import type { EarEvent, EarState, Heard } from './earLogic';

const MODES = [{ kind: 'house', label: 'House', follow_up: 20 }];

function said(text: string, extra: Partial<Heard> = {}): Heard {
  return { text, worth: true, kind: 'note', words: text, closes: false, before: text, exit: null, ...extra };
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

    step = tick(state, 27, 60, false);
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
    expect(tick(step.state, 70, 60, false).events).toEqual([]);
    expect(sends(tick(step.state, 80, 60, false).events)).toEqual([{ text: 'One more thought.', kind: 'note', closedBy: 'silence' }]);
  });

  it('never sends a house request left in silence, and goes back to the journal', () => {
    const step = heardOpen(initialEar, said('Hi house, turn the', { kind: 'house', words: 'turn the', before: 'turn the' }), 0, MODES);
    const quiet = tick(step.state, 61, 60, false);
    expect(sends(quiet.events)).toEqual([]);
    expect(quiet.events[0]).toEqual({ type: 'dropped', text: 'turn the', mode: 'house' });
    expect(quiet.state.mode).toBeNull();
  });
});
