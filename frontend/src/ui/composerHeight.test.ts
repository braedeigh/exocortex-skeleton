import { describe, expect, it } from 'vitest';
import { composerHeight, dragCap, MIN_DRAG_PX, PEEK_PX, screenCap, tapCap } from './composerHeight';

// A phone, keyboard down: page 0–800, the box ends 20px above its bottom.
const screen = screenCap({ pageTop: 0, pageBottom: 800, boxBottom: 780, visibleHeight: 800 }, 150);

describe('a compose box that fills the screen and can be dragged shorter', () => {
  it('grows with the text until it reaches the screen, then stops', () => {
    expect(composerHeight(200, screen)).toBe(200);
    expect(composerHeight(2000, screen)).toBe(630);
  });

  it('still fills the screen with the keyboard up, when iOS slides the page', () => {
    // Keyboard up: 400px visible. iOS has slid the page up by 380, so every
    // position shifted — the room is the visible height less what's below the
    // box, not a mix of the two positions (which read nearly nothing).
    const slid = screenCap({ pageTop: -380, pageBottom: 420, boxBottom: 400, visibleHeight: 400 }, 150);
    expect(slid).toBe(230);
    expect(composerHeight(2000, slid)).toBe(230);
    // A tiny screen still gets a usable box.
    expect(screenCap({ pageTop: 0, pageBottom: 200, boxBottom: 200, visibleHeight: 200 }, 150)).toBe(132);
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
