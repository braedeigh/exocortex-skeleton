import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { colourToPoint, kelvinToCss, pointToColour, throttle } from './lightMath';

describe('the colour wheel', () => {
  it('reads back every colour it places, all the way round and out', () => {
    for (let hue = 0; hue < 360; hue += 15) {
      for (const saturation of [0.25, 0.6, 1]) {
        const { x, y } = colourToPoint(hue, saturation, 110);
        const back = pointToColour(x, y, 110);
        expect(back.hue).toBeCloseTo(hue, 6);
        expect(back.saturation).toBeCloseTo(saturation, 6);
      }
    }
  });
  it('puts red at the top, green a third of the way round clockwise, and caps saturation at the rim', () => {
    expect(pointToColour(0, -50, 100).hue).toBeCloseTo(0);
    expect(pointToColour(100, 0, 100).hue).toBeCloseTo(90);
    expect(pointToColour(500, 0, 100).saturation).toBe(1);
  });
});

describe('warmth on screen', () => {
  it('goes from orange to white to blue as the kelvin rises', () => {
    const [warm, mid, cool] = [1500, 6600, 9000].map((k) => kelvinToCss(k).match(/\d+/g)!.map(Number));
    expect(warm[0]).toBe(255);
    expect(warm[2]).toBeLessThan(80);
    expect(Math.min(...mid)).toBeGreaterThan(240);
    expect(cool[2]).toBe(255);
    expect(cool[0]).toBeLessThan(cool[2]);
  });
});

describe('the throttle', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('sends at once, then at most once a wait, and always the last value of a drag', () => {
    const sent: number[] = [];
    const send = throttle((value: number) => sent.push(value), 250, () => Date.now());
    for (let value = 1; value <= 10; value++) {
      send(value);
      vi.advanceTimersByTime(50);
    }
    vi.advanceTimersByTime(1000);
    expect(sent[0]).toBe(1);
    expect(sent[sent.length - 1]).toBe(10);
    expect(sent.length).toBeLessThanOrEqual(4);
  });
});
