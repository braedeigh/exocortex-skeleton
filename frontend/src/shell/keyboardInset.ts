/**
 * keyboardInset.ts — how tall the phone keyboard is, from two numbers the
 * browser gives us. No React, no DOM: useKeyboardFit.ts reads the numbers and
 * calls this; keyboardInset.test.ts pins it.
 *
 * When the keyboard opens, iOS (and Android Chrome) keep the page's layout
 * height (`innerHeight`) the same and shrink only the visual viewport — the
 * part of the page the screen still shows. The difference between the two is
 * the keyboard. The app takes that much off its own height (index.css), so the
 * whole app fits above the keyboard and nothing has to slide.
 *
 * Only the DIFFERENCE is used, never the visual height on its own. In the
 * installed iOS app `innerHeight` reads short by the status-bar inset
 * (index.css explains that quirk). Taking the visual height as the app's
 * height would bake an assumption about that quirk in; the difference only
 * says how much the keyboard took, so index.css keeps adding the inset back
 * exactly as it does with no keyboard. (Whether the visual height shares the
 * shortfall hasn't been measured on the phone — the difference is the safer
 * reading either way.)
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

export function keyboardInsetPx(viewport: { layoutHeight: number; visualHeight: number; scale: number }): number {
  // Pinch-zoomed: the shrunken view is the zoom, so leave the app's size alone.
  if (viewport.scale > ZOOMED_SCALE) return 0;
  // The keyboard's height is what the visible area lost; small losses are noise.
  const inset = Math.round(viewport.layoutHeight - viewport.visualHeight);
  return inset >= KEYBOARD_THRESHOLD_PX ? inset : 0;
}
