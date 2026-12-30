/**
 * hooks.ts — two small behaviours the Ask page leans on.
 *
 * useAskTone: whether Ask should wear its light or its dark colours. Ask has
 * its own palette (warm paper and clay, AskPage.module.css), but it follows
 * the app's own Light / Dark / Auto switch: it looks at how dark the app's
 * current background is (the theme engine writes it as --bg on the page)
 * and goes dark when that is dark. So the Auto mode's sunset switch moves Ask
 * too, with nothing duplicated.
 *
 * useSmoothText: lets a reply's words appear evenly instead of in the lumps
 * they arrive in. The server hands words over every tenth of a second or so;
 * this reveals what has arrived a few characters per frame, faster when it
 * falls behind, so the typing reads as a steady stream.
 */
import { useEffect, useRef, useState } from 'react';
import { subscribeTheme } from '../../theme/engine';
import { parseColor, relativeLuminance } from '../../theme/contrast';

export type AskTone = 'light' | 'dark';

function currentTone(): AskTone {
  if (typeof window === 'undefined') return 'light';
  const background = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  const rgb = parseColor(background);
  if (!rgb) return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  return relativeLuminance(rgb) < 0.2 ? 'dark' : 'light';
}

export function useAskTone(): AskTone {
  const [tone, setTone] = useState<AskTone>(currentTone);
  useEffect(() => {
    const check = () => setTone(currentTone());
    const unsubscribe = subscribeTheme(check);
    // The engine re-colours the page every two minutes on its own (Auto
    // follows the sun), without telling listeners — so look again as often.
    const timer = window.setInterval(check, 60_000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, []);
  return tone;
}

export function useSmoothText(target: string, active: boolean): string {
  const [shown, setShown] = useState(active ? '' : target);
  const shownRef = useRef(shown);
  const targetRef = useRef(target);
  targetRef.current = target;

  useEffect(() => {
    if (!active) {
      shownRef.current = targetRef.current;
      setShown(targetRef.current);
      return;
    }
    let frame = 0;
    const step = () => {
      const goal = targetRef.current;
      let current = shownRef.current;
      if (!goal.startsWith(current)) current = '';
      if (current.length < goal.length) {
        const behind = goal.length - current.length;
        const next = goal.slice(0, current.length + Math.max(2, Math.ceil(behind / 10)));
        shownRef.current = next;
        setShown(next);
      }
      frame = window.requestAnimationFrame(step);
    };
    frame = window.requestAnimationFrame(step);
    return () => window.cancelAnimationFrame(frame);
  }, [active]);

  return active ? shown : target;
}
