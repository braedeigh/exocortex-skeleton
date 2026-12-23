/**
 * keepBottomOnResize.ts — when a scrolling pane gets shorter or taller, keep
 * what's at its BOTTOM edge in place, the way a chat app does — unless she is
 * typing in a field higher up in the pane, in which case that field stays put.
 *
 * A browser keeps a pane's top edge fixed when the pane changes height. That's
 * wrong for a conversation: when the phone keyboard opens, the app shrinks to
 * fit above it (shell/useKeyboardFit.ts), the conversation pane loses that
 * height, and the newest messages — the ones right above the box she's typing
 * in — drop out of view below it. This shifts the pane's scroll by however much
 * its height changed, so the bottom stays put: open the keyboard and the
 * latest messages ride up with the box; close it and they ride back down, with
 * more of the past showing above. It also holds while her message box grows
 * taller as she types.
 *
 * The one thing that must never move is what she's touching. So when the
 * focused text field sits INSIDE the pane (a journal card opened for editing
 * mid-day), the pane keeps its top edge instead, and only scrolls if the
 * keyboard would otherwise cover that field. A box marked `data-bottom-dock`
 * (the journal's sticky bottom composer) counts as the bottom, not as "inside".
 *
 * Closing mirrors opening: a pane that grew back uses the same choice as the
 * shrink before it, so a shift made on the way up is undone on the way down
 * and nothing is shifted on the way down that wasn't on the way up.
 * `resizeShift` holds that rule, with no DOM, so keepBottomOnResize.test.ts
 * can pin it.
 *
 * Used by the Observatory conversation (features/observatory/useScrollContract.ts)
 * and the journal's day stream (features/journal/CardStream.tsx).
 *
 * Prompts: "When I open keyboard the messages no longer scroll above where I'm
 * typing. Annoying." Then a design pass on the whole keyboard experience: the
 * thing under her finger never moves, and closing mirrors opening.
 */

/** How the pane answered its last shrink: kept its bottom edge, or its top. */
export type Hold = 'bottom' | 'top';

/**
 * What one height change does. `change` is how much the pane lost (positive)
 * or gained (negative). `wantsBottom` is today's answer — no pinned veto, and
 * no field she's typing in sitting mid-pane. A shrink decides the hold from
 * that; a growth reuses the shrink's hold, so the two always pair up.
 */
export function resizeShift(
  change: number,
  lastShrinkHold: Hold | null,
  wantsBottom: boolean,
): { scrollBy: number; hold: Hold | null } {
  if (change === 0) return { scrollBy: 0, hold: lastShrinkHold };
  const today: Hold = wantsBottom ? 'bottom' : 'top';
  const shrinking = change > 0;
  const hold = shrinking ? today : lastShrinkHold ?? today;
  return { scrollBy: hold === 'bottom' ? change : 0, hold: shrinking ? hold : lastShrinkHold };
}

/** The text field she's typing in, when it sits inside `el` and isn't its
 * bottom dock — the case where the pane keeps its top edge. */
function focusedFieldInside(el: HTMLElement): HTMLElement | null {
  const active = document.activeElement as HTMLElement | null;
  if (!active || active === el || !el.contains(active)) return null;
  const typing = active.tagName === 'TEXTAREA' || active.tagName === 'INPUT' || active.isContentEditable;
  if (!typing || active.closest('[data-bottom-dock]')) return null;
  return active;
}

/** Watch `el`'s height and keep its bottom edge's content in place. `when`
 * can veto a shift (a pane pinned some other way). Returns a stop function. */
export function keepBottomOnResize(el: HTMLElement, when: () => boolean = () => true): () => void {
  if (typeof ResizeObserver === 'undefined') return () => {};
  let lastHeight = el.clientHeight;
  let lastShrinkHold: Hold | null = null;
  // A resize observer on the pane itself: its callback runs after layout, so
  // the new height is already in place when the scroll is shifted.
  const observer = new ResizeObserver(() => {
    const height = el.clientHeight;
    const change = lastHeight - height;
    lastHeight = height;
    const field = focusedFieldInside(el);
    const step = resizeShift(change, lastShrinkHold, when() && !field);
    lastShrinkHold = step.hold;
    if (step.scrollBy !== 0) el.scrollTop += step.scrollBy;
    // Keep the field she's typing in on screen: if the shrink left its bottom
    // under the pane's bottom edge, scroll just enough to show it — but never
    // so far that its own top line goes off the top.
    if (field && change > 0) {
      const pane = el.getBoundingClientRect();
      const box = field.getBoundingClientRect();
      const hidden = box.bottom - pane.bottom;
      if (hidden > 0) el.scrollTop += Math.max(0, Math.min(hidden + 8, box.top - pane.top - 8));
    }
  });
  observer.observe(el);
  return () => observer.disconnect();
}
