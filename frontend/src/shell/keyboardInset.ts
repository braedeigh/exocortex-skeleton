/**
 * keyboardInset.ts — how tall the phone keyboard is, from two numbers the
 * browser gives us. No React, no DOM: useKeyboardFit.ts reads the numbers and
 * calls this; keyboardInset.test.ts pins it.
 *
 * When the keyboard opens, the visible part of the page (the visual
 * viewport) gets shorter by the keyboard's height. The app takes that much off
 * its own height (index.css), so the whole app fits above the keyboard and
 * nothing has to slide.
 *
 * Two readings of "how much the visible part lost", and the larger wins:
 * - against a baseline: the visible height last seen with no text box focused
 *   (useKeyboardFit.ts keeps it). This is the one that is right on her phone.
 *   Measured there in the installed app with an on-screen readout: visible
 *   height 956 with no keyboard, 568 with it up, so the keyboard (with its
 *   form bar) took 388; the app then ended at 568, flush on the form bar.
 * - against the page's layout height (`innerHeight`). On her phone that reads
 *   894, short by the 62px status-bar inset (index.css explains the quirk),
 *   while the visible height is not short — so this reading comes out 62px
 *   too small there and loses the max. It stays as a fallback for a browser
 *   where no baseline was seen yet.
 *
 * The visual height is never used as the app's height directly: index.css
 * keeps its own height rule and only takes the keyboard's height off it.
 *
 * Prompt: "I'm also having this issue with new iPhone update where things are
 * frosted at the top a little" — the keyboard slid the page under the status
 * bar; the fix is to stop the slide.
 */

/** Below this the difference is browser-toolbar wobble or rounding, not a
 * keyboard. The smallest phone keyboard is well over twice this. */
export const KEYBOARD_THRESHOLD_PX = 80;

/** Past this zoom she has pinched in: the visual viewport is small because
 * she is zoomed, not because a keyboard is up. */
const ZOOMED_SCALE = 1.01;

export function keyboardInsetPx(viewport: {
  layoutHeight: number;
  visualHeight: number;
  /** The visible height with no text box focused; the current one if unknown. */
  baselineHeight: number;
  /** How wide the visible area was when that baseline was taken, and is now.
   * Different widths mean the phone turned since: the baseline belongs to the
   * other orientation and says nothing about this one. */
  baselineWidth: number;
  visualWidth: number;
  scale: number;
}): number {
  // Pinch-zoomed: the shrunken view is the zoom, so leave the app's size alone.
  if (viewport.scale > ZOOMED_SCALE) return 0;
  // The baseline only counts in the orientation it was taken in. Turned with
  // the keyboard up, a portrait baseline (956) against a landscape view would
  // read the keyboard hundreds of pixels too tall and fold the app away.
  const sameTurn = Math.abs(viewport.baselineWidth - viewport.visualWidth) <= 1;
  const baseline = sameTurn ? viewport.baselineHeight : viewport.visualHeight;
  // The keyboard's height is what the visible area lost, by either reading;
  // small losses are noise.
  const lost = Math.max(viewport.layoutHeight - viewport.visualHeight, baseline - viewport.visualHeight);
  const inset = Math.round(lost);
  return inset >= KEYBOARD_THRESHOLD_PX ? inset : 0;
}
