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

/** Past this height the box has clearly grown, and the grip appears. */
export const GRIP_SHOWS_AT_PX = 100;

/**
 * The screen's room for the box: from its bottom edge up to the top of what
 * she can see, less `reservePx` kept clear for the page header and controls
 * above it. `visibleTop`/`visibleBottom` are the visible area's edges (the
 * phone's keyboard is already excluded from it). Never below `floorPx`, so a
 * tiny landscape screen still gets a usable box.
 */
export function screenCap(
  boxBottom: number,
  visibleTop: number,
  visibleBottom: number,
  reservePx: number,
  floorPx = 132,
): number {
  const bottom = Math.min(boxBottom, visibleBottom);
  return Math.max(floorPx, Math.round(bottom - visibleTop - reservePx));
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
