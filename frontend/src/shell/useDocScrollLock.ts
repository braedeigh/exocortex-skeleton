import { useEffect } from 'react';

/**
 * Document scroll lock — the page itself never stays scrolled.
 *
 * Nothing in the app scrolls the document on purpose: body is overflow:hidden
 * (index.css) and every pane scrolls inside itself. Yet iOS Safari/PWA still
 * scrolls the document on its own now and then, and can leave it stuck at an
 * offset that shows the tail of the layout as a big blank block risen from the
 * bottom (dev note 9e7ee56f, seen even after tapping a plain checkbox).
 *
 * So this enforces the rule directly: any document scroll is snapped back to 0
 * the moment it happens. There is no exception for a focused text box. While
 * the phone keyboard is open the app is already sized to fit above it
 * (useKeyboardFit.ts), so the box she's typing in is on screen without iOS
 * sliding the page to reveal it. Inner-pane scrolling is untouched: scroll
 * events don't bubble, so the window listener only ever sees document scrolls.
 */
export function useDocScrollLock() {
  useEffect(() => {
    // Snap any document scroll back to the top.
    const onScroll = () => {
      const el = document.scrollingElement || document.documentElement;
      if (window.scrollY !== 0 || el.scrollTop !== 0) window.scrollTo(0, 0);
    };
    window.addEventListener('scroll', onScroll);
    return () => window.removeEventListener('scroll', onScroll);
  }, []);
}
