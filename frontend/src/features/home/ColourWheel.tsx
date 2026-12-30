/**
 * ColourWheel — pick a light's colour by touching a wheel: round the wheel
 * is the hue, out from the centre is how saturated (white at the middle,
 * full colour at the rim). Drag the knob, or tap anywhere on the wheel.
 *
 * The wheel is two CSS gradients stacked (every hue round a circle, and a
 * white centre fading out), so there is no image to load. The point <->
 * colour arithmetic is in lightMath.ts. It calls onChange on every move;
 * the caller throttles what goes to the bulb.
 */
import { useRef } from 'react';
import type { PointerEvent } from 'react';
import { colourToPoint, pointToColour } from './lightMath';
import styles from './HomePage.module.css';

interface Props {
  hue: number;
  saturation: number;
  disabled?: boolean;
  onChange: (colour: { hue: number; saturation: number }) => void;
  onDone?: () => void;
}

export function ColourWheel({ hue, saturation, disabled, onChange, onDone }: Props) {
  const wheel = useRef<HTMLDivElement>(null);

  // Turn the pointer's place into a colour, measured from the wheel's centre.
  const pick = (event: PointerEvent<HTMLDivElement>) => {
    const box = wheel.current?.getBoundingClientRect();
    if (!box) return;
    const radius = box.width / 2;
    onChange(pointToColour(event.clientX - box.left - radius, event.clientY - box.top - radius, radius));
  };

  const knob = colourToPoint(hue, saturation, 50);
  return (
    <div
      ref={wheel}
      className={styles.wheel}
      aria-label="Colour"
      role="slider"
      aria-valuetext={`hue ${Math.round(hue)}, ${Math.round(saturation * 100)}% colour`}
      aria-disabled={disabled}
      onPointerDown={(event) => {
        if (disabled) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        pick(event);
      }}
      onPointerMove={(event) => {
        if (!disabled && event.currentTarget.hasPointerCapture(event.pointerId)) pick(event);
      }}
      onPointerUp={() => onDone?.()}
    >
      <span
        className={styles.knob}
        style={{
          left: `${50 + knob.x}%`,
          top: `${50 + knob.y}%`,
          background: `hsl(${Math.round(hue)}, 100%, ${Math.round(100 - saturation * 50)}%)`,
        }}
      />
    </div>
  );
}
