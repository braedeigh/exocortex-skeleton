/**
 * composerHeight.ts — the arithmetic behind a compose box that grows to fill
 * the screen as she writes, but that she can drag shorter to see what's
 * behind it. No React, no DOM: ComposerGrip.tsx reads the measurements and
 * calls these. Used by the Observatory composer and the journal's bottom
 * composer.
 *
 * The rule, in one line: the box is as tall as its text, but never taller
 * than its cap. The cap is the screen's room above the box unless she has
 * dragged the grip, in which case it is wherever she left it.
 *
 * Prompt that produced it: "make the input text bubble on the phone expand to
 * fit the screen as I type a lot, but I can resize it to look at what's
 * behind it — on the observatory and the journal."
 */

/** How short a tap on the grip folds the box: about three lines of text. */
export const PEEK_PX = 96;

/** The smallest she can drag it to: one comfortable row. */
export const MIN_DRAG_PX = 44;

/** Past this much text the box has clearly grown, and the grip appears.
 * Below it the grip is gone and any dragged size is forgotten. */
export const GRIP_SHOWS_AT_PX = 100;

/**
 * The screen's room for the box, from distances alone: the smaller of how far
 * its bottom edge sits below the top of the page (the page here is the box
 * holding the route, below the top tabs — ComposerGrip.tsx picks it), and the
 * visible height less whatever sits below the box. Less `reservePx` kept clear
 * for the page header and controls. Never below `floorPx`, so a tiny screen
 * still gets a usable box.
 *
 * Every input is a distance between two edges or a height, never a position
 * against the screen, as a guard. The app now shrinks to fit above the phone
 * keyboard (shell/useKeyboardFit.ts), so the page holds still and the two
 * agree; but if iOS ever slides the page up again, the positions it reports
 * for the page and for the visible screen disagree about where "top" is —
 * mixing them once read the room as nearly nothing and pinned the box at the
 * floor, about five lines. (useFloatRoom.ts in the Observatory measures the
 * same way for the same reason.)
 */
export function screenCap(
  edges: { pageTop: number; pageBottom: number; boxBottom: number; visibleHeight: number },
  reservePx: number,
  floorPx = 132,
): number {
  const belowBox = edges.pageBottom - edges.boxBottom;
  const room = Math.min(edges.boxBottom - edges.pageTop, edges.visibleHeight - belowBox);
  return Math.max(floorPx, Math.round(room - reservePx));
}

/** The box's height: its text's height, held under the cap. */
export function composerHeight(contentPx: number, capPx: number): number {
  return Math.min(contentPx, capPx);
}

/**
 * Where a drag of the grip leaves the cap. The box grows upward, so moving
 * the finger UP (a smaller y) makes it taller. Clamped between one row and
 * the screen's room.
 */
export function dragCap(startHeight: number, startY: number, y: number, maxPx: number): number {
  const next = startHeight + (startY - y);
  return Math.round(Math.max(MIN_DRAG_PX, Math.min(maxPx, next)));
}

/**
 * What a tap on the grip does: a box that's folded down (shorter than the
 * screen's room and shorter than its text) opens back up to full; anything
 * else folds to the peek height. Returns the new user cap; null means "no
 * cap of hers, follow the screen".
 */
export function tapCap(currentHeight: number, contentPx: number, screenPx: number): number | null {
  const folded = currentHeight < Math.min(contentPx, screenPx) - 1;
  return folded ? null : PEEK_PX;
}
