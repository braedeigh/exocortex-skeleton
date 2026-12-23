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
 * - against the page's layout height (`innerHeight`), which iOS has long kept
 *   the same while the keyboard is up;
 * - against a baseline: the visible height last seen with no text box focused
 *   (useKeyboardFit.ts keeps it). This one doesn't depend on `innerHeight`
 *   holding still. The first reading came out 0 on her phone in the
 *   installed app (the box ended up behind the keyboard), so which numbers
 *   iOS actually moves there is still being measured (KeyboardReadout.tsx).
 *
 * The visual height is never used as the app's height directly. In the
 * installed iOS app `innerHeight` reads short by the status-bar inset
 * (index.css explains that quirk); a difference only says how much the
 * keyboard took, so index.css keeps adding the inset back as it does with no
 * keyboard.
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
  scale: number;
}): number {
  // Pinch-zoomed: the shrunken view is the zoom, so leave the app's size alone.
  if (viewport.scale > ZOOMED_SCALE) return 0;
  // The keyboard's height is what the visible area lost, by either reading;
  // small losses are noise.
  const lost = Math.max(
    viewport.layoutHeight - viewport.visualHeight,
    viewport.baselineHeight - viewport.visualHeight,
  );
  const inset = Math.round(lost);
  return inset >= KEYBOARD_THRESHOLD_PX ? inset : 0;
}
