/**
 * keyboardInset.test.ts — pins the keyboard height the app takes off its own
 * height, so the app ends exactly at the keyboard's top edge on her phone
 * whichever numbers iOS moves, and stays full height when no keyboard is up.
 */
import { describe, expect, it } from 'vitest';
import { keyboardInsetPx } from './keyboardInset';

describe('keyboardInsetPx', () => {
  it('ends the app exactly at the top of the keyboard, on the numbers measured on her phone', () => {
    // Her phone in the installed app, read off an on-screen readout:
    // innerHeight 894 (short by the 62px top inset), visible height 956 with
    // no box focused and 568 with the keyboard up.
    const inset = keyboardInsetPx({ layoutHeight: 894, visualHeight: 568, baselineHeight: 956, baselineWidth: 440, visualWidth: 440, scale: 1 });
    expect(inset).toBe(388);
    // index.css: html height = layout + top inset - keyboard. It must equal
    // the visible height, so the message box sits right on the keyboard.
    expect(894 + 62 - inset).toBe(568);
    // And if iOS shrank the layout height along with the keyboard, the
    // baseline still finds the same keyboard.
    expect(keyboardInsetPx({ layoutHeight: 568, visualHeight: 568, baselineHeight: 956, baselineWidth: 440, visualWidth: 440, scale: 1 })).toBe(388);
  });

  it('leaves the app full height with no keyboard, a toolbar wobble, or a pinch-zoom', () => {
    const noKeyboard = keyboardInsetPx({ layoutHeight: 894, visualHeight: 894, baselineHeight: 894, baselineWidth: 440, visualWidth: 440, scale: 1 });
    const toolbarWobble = keyboardInsetPx({ layoutHeight: 894, visualHeight: 850.4, baselineHeight: 894, baselineWidth: 440, visualWidth: 440, scale: 1 });
    const pinchZoomed = keyboardInsetPx({ layoutHeight: 894, visualHeight: 447, baselineHeight: 894, baselineWidth: 440, visualWidth: 440, scale: 2 });
    expect([noKeyboard, toolbarWobble, pinchZoomed]).toEqual([0, 0, 0]);
  });

  it('still fits a turned phone with the keyboard up, instead of folding the app away', () => {
    // Baseline taken in portrait (956 tall, 440 wide); she turns the phone
    // with the keyboard up. Landscape: no status-bar inset, layout 440 tall,
    // visible 230 above the keyboard. The keyboard is the 210 it lost, not
    // 956 - 230 = 726.
    const turned = keyboardInsetPx({
      layoutHeight: 440, visualHeight: 230, baselineHeight: 956, baselineWidth: 440, visualWidth: 956, scale: 1,
    });
    expect(turned).toBe(210);
  });
});
