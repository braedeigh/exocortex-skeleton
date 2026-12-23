import { describe, expect, it } from 'vitest';
import { composerHeight, dragCap, MIN_DRAG_PX, PEEK_PX, screenCap, tapCap } from './composerHeight';

// A phone: 800px visible, keyboard already excluded, box bottom at 780.
const screen = screenCap(780, 0, 800, 150);

describe('a compose box that fills the screen and can be dragged shorter', () => {
  it('grows with the text until it reaches the screen, then stops', () => {
    expect(composerHeight(200, screen)).toBe(200);
    expect(composerHeight(2000, screen)).toBe(630);
  });

  it('measures the room against the keyboard, not the box hidden under it', () => {
    // Keyboard up: only the top 400px are visible, the box bottom is below it.
    expect(screenCap(780, 0, 400, 150)).toBe(250);
    // A tiny screen still gets a usable box.
    expect(screenCap(200, 0, 200, 150)).toBe(132);
  });

  it('lets her drag it down to read behind it, within one row and the screen', () => {
    const cap = dragCap(630, 300, 600, screen); // finger moves 300px down
    expect(cap).toBe(330);
    expect(composerHeight(2000, cap)).toBe(330);
    expect(dragCap(630, 300, 2000, screen)).toBe(MIN_DRAG_PX);
    expect(dragCap(330, 300, -1000, screen)).toBe(screen);
  });

  it('tap folds a full box to a peek, and a folded box back to full', () => {
    expect(tapCap(630, 2000, screen)).toBe(PEEK_PX);
    expect(tapCap(PEEK_PX, 2000, screen)).toBeNull();
    // A short message that already fits is "full", so a tap folds it.
    expect(tapCap(200, 200, screen)).toBe(PEEK_PX);
  });
});
