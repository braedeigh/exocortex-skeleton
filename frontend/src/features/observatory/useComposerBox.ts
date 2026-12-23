/**
 * useComposerBox.ts — the compose textarea's mechanics, in one place: the
 * ref, the autosize, and the three ways text enters the box outside her
 * typing. ObservatoryPage had grown three hand-rolled copies of
 * "set the value, reset the height, autosize" (draft prefill, send-failure
 * restore, memory-prompt cancel) — one drifting copy per failure path, which
 * is exactly how a restore path rots unnoticed. Extracted 08-03.
 *
 * The box is deliberately UNCONTROLLED (a ref, not state): the page re-renders
 * per streamed word, and a controlled textarea would re-render the composer on
 * every keystroke on top of that. These helpers are the only writers.
 *
 * The autosize is the composer's hot path — it runs on every keystroke — and
 * measuring a textarea is a trap. Setting height to 'auto' and then reading
 * scrollHeight forces the browser to re-lay-out the page synchronously before
 * it can answer, so the naive version stalls each keypress by a cost that
 * grows with the size of the transcript underneath. It reads as typing lag in
 * a long session and feels fine in a short one. Two guards below keep it off
 * that path: the measurement is coalesced into one animation frame, and the
 * layout-destroying 'auto' reset only happens when the text could have gotten
 * SHORTER (while she's adding characters the box can only grow, and
 * scrollHeight already reports the taller content without it).
 *
 * How tall it may get: up to the screen's room above it (keeping a strip
 * clear for the toolbar and header), unless she has dragged the grip on top
 * of the box shorter — that cap and the grip itself live in
 * ui/ComposerGrip.tsx, and the page renders the grip from `grip` here.
 *
 * Prompt that produced this shape: "typing is laggy and the display in the
 * background is very jumpy" — the fix is removing the per-keystroke forced
 * reflow, not changing what the box does.
 */
import { useCallback, useEffect, useRef } from 'react';
import { needsAutoReset } from '../phone/phoneLogic';
import { useComposerGrip } from '../../ui/ComposerGrip';

/** Kept clear above the box when it grows to fill the screen: the page
 * header, the composer's toolbar row, and a sliver of the conversation. */
const SCREEN_RESERVE_PX = 130;

export function useComposerBox() {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const frameRef = useRef<number | null>(null);
  // Re-measure when the keyboard opens or closes; forced, since the text
  // didn't change but the room did.
  const refitRef = useRef<() => void>(() => {});
  const refit = useCallback(() => refitRef.current(), []);
  const grip = useComposerGrip(inputRef, { reservePx: SCREEN_RESERVE_PX, refit });
  // What the last measurement saw, so the growth guard knows whether the
  // text got longer.
  const lastLenRef = useRef(0);

  /** The measurement itself. `force` re-measures from scratch — for the paths
   * that put text in the box themselves, where the growth guard can't know
   * what changed. */
  const applyHeight = useCallback((force: boolean) => {
    const el = inputRef.current;
    if (!el) return;
    const len = el.value.length;
    if (needsAutoReset(len, lastLenRef.current, force)) el.style.height = 'auto';
    lastLenRef.current = len;
    // A keystroke that doesn't change the box's height writes nothing at all.
    // Compared against the element's own inline height, not a cache, because
    // the grip writes that height too while she drags.
    const next = `${grip.fit(el.scrollHeight)}px`;
    if (next !== el.style.height) el.style.height = next;
  }, [grip.fit]);

  /** The keystroke path: at most one measurement per frame, however fast she
   * types, and never inside the input handler where it would block the
   * character from painting. */
  const autosize = useCallback(() => {
    if (frameRef.current !== null) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      applyHeight(false);
    });
  }, [applyHeight]);

  /** Immediate, forced remeasure — for the writers below, which are rare
   * enough to afford it and need the box correct before she looks at it. */
  const resize = useCallback(() => applyHeight(true), [applyHeight]);
  refitRef.current = resize;

  useEffect(
    () => () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    },
    [],
  );

  /** Put text in the box only if she hasn't typed anything — the draft
   * prefill and the memory-prompt's "give her words back", neither of which
   * may stomp something she's since written. */
  const fillIfEmpty = useCallback(
    (text: string) => {
      const el = inputRef.current;
      if (el && !el.value.trim()) {
        el.value = text;
        resize();
      }
    },
    [resize],
  );

  /** Give a failed send's text back, ABOVE anything she's typed since —
   * a refusal must never eat what she wrote. */
  const restore = useCallback(
    (text: string) => {
      const el = inputRef.current;
      if (!el) return;
      el.value = el.value ? `${text}\n${el.value}` : text;
      resize();
    },
    [resize],
  );

  /** The send gesture's read-and-clear: the trimmed text, box emptied. */
  const take = useCallback((): string => {
    const el = inputRef.current;
    if (!el) return '';
    const text = el.value.trim();
    el.value = '';
    el.style.height = 'auto';
    // The box is empty and back to one row: say so, or the growth guard would
    // still be holding the sent message's length and skip the next reset.
    // Her dragged size goes too — the next message starts fresh.
    lastLenRef.current = 0;
    grip.release();
    return text;
  }, [grip.release]);

  return { inputRef, autosize, fillIfEmpty, restore, take, grip };
}
