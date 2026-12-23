import { useEffect } from 'react';

/**
 * Document scroll lock — the page itself never stays scrolled, except when
 * iOS has to scroll it to show the box she's typing in.
 *
 * Nothing in the app scrolls the document on purpose: body is overflow:hidden
 * (index.css) and every pane scrolls inside itself. Yet iOS Safari/PWA still
 * scrolls the document on its own now and then, and can leave it stuck at an
 * offset that shows the tail of the layout as a big blank block risen from the
 * bottom (dev note 9e7ee56f, seen even after tapping a plain checkbox). So any
 * document scroll is snapped back to 0 the moment it happens.
 *
 * One exception: a text box has focus and the app has NOT shrunk to fit above
 * the keyboard (useKeyboardFit.ts sets `data-keyboard` on <html> when it has).
 * Then iOS's own slide is the only thing keeping the box in view, so it is
 * left alone, and corrected once the keyboard goes away (visualViewport
 * resize / focusout). When the fit has taken, the box is already above the
 * keyboard and the slide is snapped back like any other. Inner-pane scrolling
 * is untouched: scroll events don't bubble, so the window listener only ever
 * sees document scrolls.
 */

const NON_TEXT_INPUT_TYPES = new Set([
  'checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'file', 'color', 'image',
]);

/** True while an element that summons the software keyboard has focus. */
export function keyboardMayHoldViewport(): boolean {
  const el = document.activeElement as HTMLElement | null;
  if (!el) return false;
  if (el.isContentEditable) return true;
  const tag = el.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') return !NON_TEXT_INPUT_TYPES.has((el as HTMLInputElement).type);
  return false;
}

/** True while iOS's slide is what keeps the focused box in view: a text box
 * has focus but the app hasn't been shrunk above the keyboard. */
function slideIsNeeded(): boolean {
  return keyboardMayHoldViewport() && !document.documentElement.hasAttribute('data-keyboard');
}

function snapBack() {
  const el = document.scrollingElement || document.documentElement;
  if (window.scrollY !== 0 || el.scrollTop !== 0) window.scrollTo(0, 0);
}

export function useDocScrollLock() {
  useEffect(() => {
    // Snap any document scroll back to the top, unless the slide is needed.
    const onScroll = () => {
      if (!slideIsNeeded()) snapBack();
    };

    // Keyboard dismissed (or any visual-viewport change) — if the slide isn't
    // needed anymore, whatever offset the keyboard left is stray.
    const onViewportChange = () => {
      if (!slideIsNeeded()) snapBack();
    };

    // Focus left a text box: give the keyboard-dismiss viewport change a beat
    // to land, then correct.
    const onFocusOut = () => {
      setTimeout(() => {
        if (!slideIsNeeded()) snapBack();
      }, 350);
    };

    window.addEventListener('scroll', onScroll);
    window.visualViewport?.addEventListener('resize', onViewportChange);
    document.addEventListener('focusout', onFocusOut);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.visualViewport?.removeEventListener('resize', onViewportChange);
      document.removeEventListener('focusout', onFocusOut);
    };
  }, []);
}
