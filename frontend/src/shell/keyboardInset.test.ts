/**
 * keyboardInset.test.ts — pins the keyboard height the app takes off its own
 * height, so the app ends exactly at the keyboard's top edge on her phone and
 * stays full height whenever no keyboard is up.
 */
import { describe, expect, it } from 'vitest';
import { keyboardInsetPx } from './keyboardInset';

describe('keyboardInsetPx', () => {
  it('fits the app above the keyboard on her phone, with the status-bar quirk still cancelled', () => {
    // Her phone in the installed app: screen 956, innerHeight 894 (short by
    // the 62px top inset); keyboard up leaves a visible height of about 560,
    // so the keyboard took 894 - 560 = 334.
    const inset = keyboardInsetPx({ layoutHeight: 894, visualHeight: 560, scale: 1 });
    expect(inset).toBe(334);
    // index.css: html height = layout + top inset - keyboard. It must end at
    // the keyboard's top edge, which sits at screen height - keyboard height.
    const htmlHeight = 894 + 62 - inset;
    expect(htmlHeight).toBe(956 - 334);
  });

  it('leaves the app full height with no keyboard, a toolbar wobble, or a pinch-zoom', () => {
    const noKeyboard = keyboardInsetPx({ layoutHeight: 894, visualHeight: 894, scale: 1 });
    const toolbarWobble = keyboardInsetPx({ layoutHeight: 894, visualHeight: 850.4, scale: 1 });
    const pinchZoomed = keyboardInsetPx({ layoutHeight: 894, visualHeight: 447, scale: 2 });
    expect([noKeyboard, toolbarWobble, pinchZoomed]).toEqual([0, 0, 0]);
  });
});
