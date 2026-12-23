/**
 * ComposerGrip.tsx — lets a compose box grow to fill the screen as she types,
 * and gives her a grip bar on top of it to drag it shorter (to read what's
 * behind it) or tap to fold it to a peek and back. Shared by the Observatory
 * composer (features/observatory/useComposerBox.ts + ObservatoryPage.tsx) and
 * the journal's bottom composer (features/journal/CardStream.tsx). The math
 * lives in composerHeight.ts; this file holds the measuring and the pointer
 * handling.
 *
 * How a composer uses it:
 *   const grip = useComposerGrip(textareaRef, { reservePx, refit });
 *   …in its autosize: el.style.height = `${grip.fit(contentPx)}px`
 *   …when the box is emptied: grip.release()
 *   …render <ComposerGrip grip={grip} /> just above the textarea.
 *
 * The grip writes the textarea's height itself while she drags, so a
 * composer that caches its last-written height must compare against
 * el.style.height instead of its own cache.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { composerHeight, dragCap, GRIP_SHOWS_AT_PX, screenCap, tapCap } from './composerHeight';
import styles from './ComposerGrip.module.css';

interface GripOptions {
  /** Room kept clear above the box for the page header and controls. */
  reservePx: number;
  /** Added to scrollHeight to get the box's full height (its borders, when
   * the box is border-box sized). */
  extraPx?: number;
  /** Re-measure the box — called when the visible screen changes size (the
   * phone keyboard opening or closing, a rotation). */
  refit?: () => void;
}

export interface Grip {
  /** The height the box should be for this much content, cap applied. */
  fit: (contentPx: number) => number;
  /** Forget her dragged size — the box is empty again. */
  release: () => void;
  shown: boolean;
  onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => void;
  onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => void;
  onPointerUp: (e: React.PointerEvent<HTMLDivElement>) => void;
}

/** A drag shorter than this is a tap. */
const TAP_SLOP_PX = 6;

export function useComposerGrip(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  { reservePx, extraPx = 0, refit }: GripOptions,
): Grip {
  // Her dragged cap, or null to follow the screen. A ref, not state: the
  // composer reads it on every keystroke and nothing re-renders off it.
  const userCapRef = useRef<number | null>(null);
  const dragRef = useRef<{ startY: number; startHeight: number; contentPx: number; screenPx: number; moved: boolean } | null>(null);
  const [shown, setShown] = useState(false);

  // Measure the screen's room above the box, from the page's edges, the
  // box's bottom edge and the visible height (the visual viewport is the part
  // she can actually see, so the phone keyboard is already left out). See
  // screenCap for why only distances are used.
  //
  // "The page" is the box that holds the route — #content-host in the window
  // (routes/__root.tsx WindowRoot), or a workspace tile's own route box
  // (data-route-host, PanelRoot) — not the whole window. On a phone that keeps
  // the status-bar band and the top tabs out of the room, so the reserve
  // callers pass only has to cover the page header and the toolbar.
  const measureScreen = useCallback((el: HTMLTextAreaElement): number => {
    const host = el.closest('#content-host, [data-route-host]') ?? document.documentElement;
    const page = host.getBoundingClientRect();
    return screenCap(
      {
        pageTop: page.top,
        pageBottom: page.bottom,
        boxBottom: el.getBoundingClientRect().bottom,
        visibleHeight: window.visualViewport?.height ?? window.innerHeight,
      },
      reservePx,
    );
  }, [reservePx]);

  // Show the grip only once there's enough text to need it. It goes by the
  // text, not the box, so emptying the box (or cutting it to a line or two)
  // takes the grip away — and forgets her dragged size with it.
  const syncShown = useCallback((contentPx: number) => {
    const next = contentPx >= GRIP_SHOWS_AT_PX;
    if (!next) userCapRef.current = null;
    setShown((was) => (was === next ? was : next));
  }, []);

  const fit = useCallback(
    (contentPx: number): number => {
      const el = textareaRef.current;
      if (!el) return contentPx;
      const cap = userCapRef.current ?? measureScreen(el);
      syncShown(contentPx);
      return composerHeight(contentPx, cap);
    },
    [textareaRef, measureScreen, syncShown],
  );

  const release = useCallback(() => {
    userCapRef.current = null;
    setShown(false);
  }, []);

  // Refit when the room can have changed: the keyboard opening or closing,
  // a rotation. Three triggers, because on iOS no single one is reliably last:
  // - the visible screen resizing, a frame later (shell/useKeyboardFit.ts
  //   resizes the page off the same event, and its listener can run after
  //   this one);
  // - the box holding the page changing size, which fires after the browser
  //   has laid the page out at its new height (a resize observer);
  // - once more after the keyboard has stopped moving (a debounce: 400ms
  //   after the last resize), since iOS reports sizes mid-animation.
  // Without the last two, closing the keyboard could leave the box stuck at
  // the small size it had while the keyboard was up.
  useEffect(() => {
    if (!refit) return;
    const viewport = window.visualViewport;
    let frame: number | null = null;
    let settleTimer: number | null = null;
    const refitNextFrame = () => {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        frame = null;
        refit();
      });
    };
    const onViewportResize = () => {
      refitNextFrame();
      if (settleTimer !== null) window.clearTimeout(settleTimer);
      settleTimer = window.setTimeout(() => {
        settleTimer = null;
        refit();
      }, 400);
    };
    viewport?.addEventListener('resize', onViewportResize);
    const host = textareaRef.current?.closest('#content-host, [data-route-host]');
    const observer = host && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(refitNextFrame) : null;
    if (host) observer?.observe(host);
    return () => {
      viewport?.removeEventListener('resize', onViewportResize);
      observer?.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
      if (settleTimer !== null) window.clearTimeout(settleTimer);
    };
  }, [refit, textareaRef]);

  // The drag: remember where it started, then set the box's height straight
  // from the finger. Pointer capture keeps the drag alive if the finger
  // slides off the thin grip.
  const onPointerDown = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const el = textareaRef.current;
      if (!el) return;
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      dragRef.current = {
        startY: e.clientY,
        startHeight: el.offsetHeight,
        contentPx: el.scrollHeight + extraPx,
        screenPx: measureScreen(el),
        moved: false,
      };
    },
    [textareaRef, extraPx, measureScreen],
  );

  const onPointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      const el = textareaRef.current;
      if (!drag || !el) return;
      if (!drag.moved && Math.abs(e.clientY - drag.startY) < TAP_SLOP_PX) return;
      drag.moved = true;
      const cap = dragCap(drag.startHeight, drag.startY, e.clientY, drag.screenPx);
      userCapRef.current = cap;
      el.style.height = `${composerHeight(drag.contentPx, cap)}px`;
    },
    [textareaRef],
  );

  // A tap (no real movement) folds the box to a peek, or opens a folded
  // one back to full.
  const onPointerUp = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      const el = textareaRef.current;
      dragRef.current = null;
      if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
      if (!drag || !el || drag.moved) return;
      const cap = tapCap(el.offsetHeight, drag.contentPx, drag.screenPx);
      userCapRef.current = cap;
      el.style.height = `${composerHeight(drag.contentPx, cap ?? drag.screenPx)}px`;
    },
    [textareaRef],
  );

  return { fit, release, shown, onPointerDown, onPointerMove, onPointerUp };
}

/** The grip bar itself: a full-width strip with a pill in the middle. */
export function ComposerGrip({ grip }: { grip: Grip }) {
  if (!grip.shown) return null;
  return (
    <div
      className={styles.grip}
      role="separator"
      aria-orientation="horizontal"
      aria-label="Drag to resize the message box; tap to fold or open it"
      title="Drag to resize · tap to fold"
      onPointerDown={grip.onPointerDown}
      onPointerMove={grip.onPointerMove}
      onPointerUp={grip.onPointerUp}
      onPointerCancel={grip.onPointerUp}
    >
      <span className={styles.pill} />
    </div>
  );
}
