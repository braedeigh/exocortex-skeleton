/**
 * keepBottomOnResize.ts — when a scrolling pane gets shorter or taller, keep
 * what's at its BOTTOM edge in place, the way a chat app does.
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
 * Used by the Observatory conversation (features/observatory/useScrollContract.ts)
 * and the journal's day stream (features/journal/CardStream.tsx).
 *
 * Prompt: "When I open keyboard the messages no longer scroll above where I'm
 * typing. Annoying."
 */

/** Watch `el`'s height and keep its bottom edge's content in place. `when`
 * can veto a shift (a pane pinned some other way). Returns a stop function. */
export function keepBottomOnResize(el: HTMLElement, when: () => boolean = () => true): () => void {
  if (typeof ResizeObserver === 'undefined') return () => {};
  let lastHeight = el.clientHeight;
  // A resize observer on the pane itself: its callback runs after layout, so
  // the new height is already in place when the scroll is shifted.
  const observer = new ResizeObserver(() => {
    const height = el.clientHeight;
    const lost = lastHeight - height;
    lastHeight = height;
    if (lost !== 0 && when()) el.scrollTop += lost;
  });
  observer.observe(el);
  return () => observer.disconnect();
}
