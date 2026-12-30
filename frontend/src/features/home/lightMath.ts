/**
 * lightMath.ts — the arithmetic behind the light page's controls, kept apart
 * from the drawing so it can be tested.
 *
 * Three jobs:
 *  - the colour wheel: a point on the wheel is a colour (the angle round
 *    from the top is the hue, the distance out from the centre is how
 *    saturated it is), and back again, to place the knob;
 *  - a white light's warmth (kelvin) as a colour the screen can show, for
 *    the warmth slider and each light's swatch;
 *  - a throttle, so dragging a slider sends a few changes a second rather
 *    than one per pixel, and always sends the last one.
 *
 * Used by LightCard.tsx and ColourWheel.tsx (this folder).
 */

/** A point on the wheel (relative to its centre, in the wheel's own
 *  pixels) as {hue 0..360, saturation 0..1}. Hue 0 (red) is at the top
 *  and goes round clockwise, the way the CSS conic gradient draws it. */
export function pointToColour(x: number, y: number, radius: number): { hue: number; saturation: number } {
  const angle = (Math.atan2(x, -y) * 180) / Math.PI;
  const hue = (angle + 360) % 360;
  const saturation = Math.min(1, Math.hypot(x, y) / radius);
  return { hue, saturation };
}

/** Where a colour sits on the wheel: the inverse of pointToColour. */
export function colourToPoint(hue: number, saturation: number, radius: number): { x: number; y: number } {
  const radians = (hue * Math.PI) / 180;
  const distance = Math.max(0, Math.min(1, saturation)) * radius;
  return { x: Math.sin(radians) * distance, y: -Math.cos(radians) * distance };
}

/** A white light's warmth as an rgb() the screen can show: candle-orange
 *  at 1500K, plain white near 6500K, a cool blue above. This is a known
 *  approximation of the colour of a glowing body (Tanner Helland's fit). */
export function kelvinToCss(kelvin: number): string {
  const t = Math.max(1000, Math.min(40000, kelvin)) / 100;
  const clamp = (value: number) => Math.round(Math.max(0, Math.min(255, value)));
  const red = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
  const green = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
  const blue = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return `rgb(${clamp(red)}, ${clamp(green)}, ${clamp(blue)})`;
}

/** What a light is showing, as a screen colour: its hue when it has
 *  colour in it, its warmth when it is white. */
export function lightToCss(state: { hue: number; saturation: number; kelvin: number }): string {
  if (state.saturation < 0.05) return kelvinToCss(state.kelvin);
  return `hsl(${Math.round(state.hue)}, ${Math.round(40 + state.saturation * 60)}%, ${Math.round(85 - state.saturation * 35)}%)`;
}

/** A throttle: `call` runs at most once every `waitMs`; calls in between
 *  are folded into one that runs at the end of the wait with the newest
 *  value, so the last position of a drag is always the one sent. */
export function throttle<T>(call: (value: T) => void, waitMs: number, now: () => number = Date.now) {
  let lastRun = -Infinity;
  let pending: { value: T } | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const run = (value: T) => {
    lastRun = now();
    call(value);
  };
  return (value: T) => {
    const since = now() - lastRun;
    if (since >= waitMs && !timer) {
      run(value);
      return;
    }
    pending = { value };
    if (!timer) {
      timer = setTimeout(() => {
        timer = null;
        if (pending) {
          const { value: newest } = pending;
          pending = null;
          run(newest);
        }
      }, Math.max(0, waitMs - since));
    }
  };
}
