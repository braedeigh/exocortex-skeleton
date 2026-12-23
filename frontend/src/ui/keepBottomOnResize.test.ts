/**
 * keepBottomOnResize.test.ts — pins how a pane answers the phone keyboard
 * opening and closing: the bottom stays put when she types in the bottom box,
 * the field stays put when she types higher up, and every close undoes
 * exactly what its open did.
 */
import { describe, expect, it } from 'vitest';
import { resizeShift, type Hold } from './keepBottomOnResize';

/** Run a sequence of height changes, as the resize observer would see them,
 * and add up how far the pane's scroll moved in total. */
function run(steps: Array<{ change: number; wantsBottom: boolean }>) {
  let hold: Hold | null = null;
  let scrolled = 0;
  const each: number[] = [];
  for (const s of steps) {
    const step = resizeShift(s.change, hold, s.wantsBottom);
    hold = step.hold;
    scrolled += step.scrollBy;
    each.push(step.scrollBy);
  }
  return { scrolled, each };
}

describe('resizeShift', () => {
  it('keeps the newest messages beside the bottom box, and puts them back on close', () => {
    // Keyboard opens (pane loses 388), then closes; focus has left by then.
    const { each, scrolled } = run([
      { change: 388, wantsBottom: true },
      { change: -388, wantsBottom: false },
    ]);
    expect(each).toEqual([388, -388]);
    expect(scrolled).toBe(0);
  });

  it('leaves the day still when she edits a card mid-pane, open and close alike', () => {
    // Focus is on a card inside the pane when it opens; gone when it closes.
    // Without the mirror, the close would drop the day 388px.
    expect(
      run([
        { change: 388, wantsBottom: false },
        { change: -388, wantsBottom: true },
      ]).each,
    ).toEqual([0, 0]);
  });

  it('nets to zero over keyboard + growing box + send + close', () => {
    const { scrolled } = run([
      { change: 388, wantsBottom: true }, // keyboard up
      { change: 60, wantsBottom: true }, // her box grows two lines
      { change: -60, wantsBottom: true }, // sent: box back to one line
      { change: -388, wantsBottom: false }, // keyboard down
    ]);
    expect(scrolled).toBe(0);
  });
});
