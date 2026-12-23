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
 * is typing in already sits right above the keyboard. Then the slide iOS
 * started anyway is snapped back to the top.
 *
 * Never worse than no fit: the slide is only snapped back when a keyboard
 * height was actually found and applied. If the reading comes out 0 while she
 * types, iOS's slide is left alone (here and in useDocScrollLock.ts), because
 * it is then the only thing keeping her box in view.
 *
 * Also sets `data-keyboard` on <html> while the fit is applied, for styles
 * that only apply then (the Observatory composer drops its home-indicator
 * padding; the scroll lock reads it too). Bottom popups add the same variable
 * to their `bottom:` so they ride above the keyboard (Sudo, Approvals, Toast,
 * Sheet, NotesPill).
 *
 * Mounted once per window, in routes/__root.tsx WindowRoot, beside
 * useDocScrollLock.ts. `keyboardReading()` hands the last numbers to the
 * temporary on-screen readout (KeyboardReadout.tsx).
 */
import { useEffect } from 'react';
import { keyboardInsetPx } from './keyboardInset';
import { keyboardMayHoldViewport } from './useDocScrollLock';

/** The last numbers the fit worked from, for the temporary readout. */
const reading = { baseline: 0, inset: 0 };
export function keyboardReading(): { baseline: number; inset: number } {
  return reading;
}

export function useKeyboardFit() {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const root = document.documentElement;
    let lastInset = -1;
    let baseline = viewport.height;

    // Measure the keyboard and hand it to the stylesheet. Written only when it
    // changes, because every write re-lays-out the whole app.
    const fit = () => {
      const typing = keyboardMayHoldViewport();
      // Keep the baseline: the visible height with no text box focused (no
      // keyboard can be up then), refreshed on every rotation or resize.
      if (!typing && viewport.scale <= 1.01) baseline = viewport.height;
      const inset = typing
        ? keyboardInsetPx({
            layoutHeight: window.innerHeight,
            visualHeight: viewport.height,
            baselineHeight: baseline,
            scale: viewport.scale,
          })
        : 0;
      reading.baseline = baseline;
      reading.inset = inset;
      if (inset !== lastInset) {
        lastInset = inset;
        root.style.setProperty('--keyboard-inset', `${inset}px`);
        if (inset > 0) root.setAttribute('data-keyboard', '');
        else root.removeAttribute('data-keyboard');
      }
      // Undo the slide, but only when the app really fits above the keyboard;
      // otherwise the slide is what shows her the box.
      if (inset > 0 && (window.scrollY !== 0 || viewport.offsetTop !== 0)) window.scrollTo(0, 0);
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
