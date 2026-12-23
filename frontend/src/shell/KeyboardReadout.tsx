/**
 * KeyboardReadout.tsx — TEMPORARY. A small box of numbers shown at the top of
 * the screen while she is typing on a touch screen, so one screenshot says
 * what iOS reports with the keyboard up. To be removed once the keyboard fit
 * (useKeyboardFit.ts) is settled.
 *
 * Why it exists: the first keyboard fit read the keyboard as 0 on her phone in
 * the installed app, and a desktop browser can't fake the iPhone keyboard, so
 * the only way to learn which numbers iOS actually moves is to show them.
 *
 * The numbers: innerHeight (the page's layout height), the visible area's
 * height / offsetTop / zoom, the document's scroll, the fit's baseline and the
 * keyboard height it used, and how tall <html> actually is.
 *
 * Mounted once, in routes/__root.tsx WindowRoot.
 */
import { useEffect, useState } from 'react';
import { keyboardReading } from './useKeyboardFit';
import { keyboardMayHoldViewport } from './useDocScrollLock';

function readNumbers(): string {
  const viewport = window.visualViewport;
  const { baseline, inset } = keyboardReading();
  const html = document.documentElement;
  return [
    `inner ${window.innerHeight}`,
    `vv.h ${viewport ? Math.round(viewport.height) : '-'}`,
    `vv.top ${viewport ? Math.round(viewport.offsetTop) : '-'}`,
    `scale ${viewport ? viewport.scale.toFixed(2) : '-'}`,
    `scrollY ${Math.round(window.scrollY)}`,
    `base ${Math.round(baseline)}`,
    `inset ${inset}`,
    `html ${html.clientHeight}/${Math.round(html.getBoundingClientRect().height)}`,
  ].join(' · ');
}

export function KeyboardReadout() {
  const [text, setText] = useState<string | null>(null);
  const [offsetTop, setOffsetTop] = useState(0);

  useEffect(() => {
    // Touch screens only: this is about the phone keyboard.
    if (!window.matchMedia('(pointer: coarse)').matches) return;

    // Refresh the numbers while a text box has focus; hide them otherwise.
    // A quarter-second tick plus the viewport events catches the keyboard
    // mid-animation as well as settled.
    const refresh = () => {
      if (!keyboardMayHoldViewport()) {
        setText(null);
        return;
      }
      setText(readNumbers());
      setOffsetTop(window.visualViewport?.offsetTop ?? 0);
    };
    const timer = window.setInterval(refresh, 250);
    window.visualViewport?.addEventListener('resize', refresh);
    window.visualViewport?.addEventListener('scroll', refresh);
    document.addEventListener('focusin', refresh);
    document.addEventListener('focusout', refresh);
    return () => {
      window.clearInterval(timer);
      window.visualViewport?.removeEventListener('resize', refresh);
      window.visualViewport?.removeEventListener('scroll', refresh);
      document.removeEventListener('focusin', refresh);
      document.removeEventListener('focusout', refresh);
    };
  }, []);

  if (!text) return null;
  // Pinned just under the status bar of whatever part of the page is visible,
  // and never in the way of a tap.
  return (
    <div
      style={{
        position: 'fixed',
        top: `calc(env(safe-area-inset-top, 0px) + ${offsetTop + 4}px)`,
        left: 8,
        right: 8,
        zIndex: 300,
        padding: '4px 8px',
        borderRadius: 8,
        background: 'rgba(0, 0, 0, 0.8)',
        color: '#7fffa0',
        fontFamily: 'ui-monospace, monospace',
        fontSize: 12,
        lineHeight: 1.4,
        pointerEvents: 'none',
      }}
    >
      {text}
    </div>
  );
}
