/**
 * keyboardInset.test.ts — pins the keyboard height the app takes off its own
 * height, so the app ends exactly at the keyboard's top edge on her phone
 * whichever numbers iOS moves, and stays full height when no keyboard is up.
 */
import { describe, expect, it } from 'vitest';
import { keyboardInsetPx } from './keyboardInset';

describe('keyboardInsetPx', () => {
  it('finds the keyboard on her phone whether or not iOS also shrinks the layout height', () => {
    // Her phone in the installed app: innerHeight 894 (short by the 62px top
    // inset), visible height 894 with no box focused, about 560 with the
    // keyboard up — so the keyboard took 334.
    const layoutHolds = keyboardInsetPx({ layoutHeight: 894, visualHeight: 560, baselineHeight: 894, scale: 1 });
    const layoutShrinksToo = keyboardInsetPx({ layoutHeight: 560, visualHeight: 560, baselineHeight: 894, scale: 1 });
    expect([layoutHolds, layoutShrinksToo]).toEqual([334, 334]);
    // index.css: html height = layout + top inset - keyboard. It must end at
    // the keyboard's top edge, which sits at screen height - keyboard height.
    expect(894 + 62 - layoutHolds).toBe(956 - 334);
  });

  it('leaves the app full height with no keyboard, a toolbar wobble, or a pinch-zoom', () => {
    const noKeyboard = keyboardInsetPx({ layoutHeight: 894, visualHeight: 894, baselineHeight: 894, scale: 1 });
    const toolbarWobble = keyboardInsetPx({ layoutHeight: 894, visualHeight: 850.4, baselineHeight: 894, scale: 1 });
    const pinchZoomed = keyboardInsetPx({ layoutHeight: 894, visualHeight: 447, baselineHeight: 894, scale: 2 });
    expect([noKeyboard, toolbarWobble, pinchZoomed]).toEqual([0, 0, 0]);
  });
});
