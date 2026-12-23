/**
 * useKeyboardFit.ts — shrinks the app to the space above the phone keyboard
 * while it is open, so the page holds still instead of sliding up.
 *
 * Left alone, iOS opens the keyboard over the bottom of the page and then
 * scrolls the whole document up to bring the focused box into view. That
 * slide put the top tabs, the page header and a line of conversation under the
 * status bar, where the new iOS draws a frosted blur. Here, instead, the
 * keyboard's height (keyboardInset.ts) goes onto the page as the CSS variable
 * `--keyboard-inset`; index.css takes it off the app's height, so the box she
 * is typing in already sits right above the keyboard and nothing needs
 * revealing. Then any slide iOS started anyway is snapped back to the top.
 *
 * Also sets `data-keyboard` on <html> while the keyboard is up, for styles
 * that only apply then (the Observatory composer drops its home-indicator
 * padding). Bottom popups add the same variable to their `bottom:` so they
 * ride above the keyboard too (Sudo, Approvals, Toast, Sheet, NotesPill).
 *
 * Mounted once per window, in routes/__root.tsx WindowRoot, beside
 * useDocScrollLock.ts (which snaps any other stray document scroll back).
 */
import { useEffect } from 'react';
import { keyboardInsetPx } from './keyboardInset';

export function useKeyboardFit() {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const root = document.documentElement;
    let lastInset = -1;

    // Measure the keyboard and hand it to the stylesheet. Written only when it
    // changes, because every write re-lays-out the whole app.
    const fit = () => {
      const inset = keyboardInsetPx({
        layoutHeight: window.innerHeight,
        visualHeight: viewport.height,
        scale: viewport.scale,
      });
      if (inset !== lastInset) {
        lastInset = inset;
        root.style.setProperty('--keyboard-inset', `${inset}px`);
        if (inset > 0) root.setAttribute('data-keyboard', '');
        else root.removeAttribute('data-keyboard');
      }
      // Undo the slide: the app now fits above the keyboard, so the document
      // never needs to be scrolled.
      if (window.scrollY !== 0 || viewport.offsetTop !== 0) window.scrollTo(0, 0);
    };
    fit();

    // Measure again whenever the keyboard can have moved: the visible area
    // resizes or scrolls, or focus enters or leaves a field. Focus changes come
    // a beat before the keyboard finishes, so they are re-run on the next frame.
    const fitSoon = () => requestAnimationFrame(fit);
    viewport.addEventListener('resize', fit);
    viewport.addEventListener('scroll', fit);
    document.addEventListener('focusin', fitSoon);
    document.addEventListener('focusout', fitSoon);
    return () => {
      viewport.removeEventListener('resize', fit);
      viewport.removeEventListener('scroll', fit);
      document.removeEventListener('focusin', fitSoon);
      document.removeEventListener('focusout', fitSoon);
      root.style.removeProperty('--keyboard-inset');
      root.removeAttribute('data-keyboard');
    };
  }, []);
}
