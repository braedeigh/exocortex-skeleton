/**
 * LightCard — one light's controls, the way the LIFX app's adjuster has
 * them: a power switch, brightness, a colour wheel (colour bulbs only) and
 * a warmth slider over the bulb's own kelvin range, warm to cool.
 *
 * `target` is the light's id, or "all" for the Both card, which drives
 * every light at once. Changes go to the bulb WHILE dragging, a few a
 * second (the throttle in lightMath.ts), with a short fade so they look
 * smooth. What the card shows is its own copy of the state, changed as she
 * drags; a moment after she stops, the page reads the bulbs again
 * (onSettled) and the card takes the real state.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ColourWheel } from './ColourWheel';
import { changeLight } from './homeApi';
import type { Light, LightCapabilities, LightChange, LightState } from './homeApi';
import { kelvinToCss, lightToCss, throttle } from './lightMath';
import styles from './HomePage.module.css';

interface Props {
  target: string;
  title: string;
  capabilities: LightCapabilities;
  state: LightState | null;
  reachable: boolean;
  error?: string;
  onSettled: () => void;
}

const SEND_EVERY_MS = 250;
const FADE_WHILE_DRAGGING_MS = 250;

export function LightCard({ target, title, capabilities, state, reachable, error, onSettled }: Props) {
  const [shown, setShown] = useState<LightState | null>(state);
  const [failed, setFailed] = useState<string | null>(null);
  const busyUntil = useRef(0);
  const settleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Take the real state from the page, unless she is in the middle of a
  // change (then her own copy is newer than what the bulb last said).
  useEffect(() => {
    if (Date.now() > busyUntil.current) setShown(state);
  }, [state]);

  // Send a change to the bulb, folded to a few a second while dragging.
  const send = useMemo(
    () =>
      throttle((change: LightChange) => {
        changeLight(target, { duration_ms: FADE_WHILE_DRAGGING_MS, ...change })
          .then((answer) => {
            const missing = answer.lights.filter((light: Light) => !light.reachable);
            setFailed(missing.length ? missing.map((light) => light.error).join(' ') : null);
          })
          .catch((err: Error) => setFailed(err.message));
      }, SEND_EVERY_MS),
    [target],
  );

  // A change from any control: show it at once, send it, and read the real
  // state back a little after the last one.
  const change = (part: LightChange) => {
    busyUntil.current = Date.now() + 2000;
    setShown((current) => (current ? { ...current, ...part } : current));
    send(part);
    if (settleTimer.current) clearTimeout(settleTimer.current);
    settleTimer.current = setTimeout(onSettled, 1500);
  };

  if (!reachable || !shown) {
    return (
      <section className={styles.card}>
        <h2 className={styles.cardTitle}>{title}</h2>
        <p className={styles.unreachable}>{error || 'Not answering.'}</p>
      </section>
    );
  }

  const warmthStops = [0, 0.25, 0.5, 0.75, 1]
    .map((share) => kelvinToCss(capabilities.kelvin_min + share * (capabilities.kelvin_max - capabilities.kelvin_min)))
    .join(', ');
  const isWhite = shown.saturation < 0.05;

  return (
    <section className={`${styles.card} ${shown.power ? '' : styles.off}`}>
      <header className={styles.cardHead}>
        <span className={styles.swatch} style={{ background: shown.power ? lightToCss(shown) : 'transparent' }} />
        <h2 className={styles.cardTitle}>{title}</h2>
        <button
          type="button"
          role="switch"
          aria-checked={shown.power}
          aria-label={`${title} power`}
          className={`${styles.switch} ${shown.power ? styles.switchOn : ''}`}
          onClick={() => change({ power: !shown.power })}
        >
          <span className={styles.switchKnob} />
        </button>
      </header>

      <label className={styles.control}>
        <span className={styles.controlLabel}>
          Brightness <span className={styles.value}>{Math.round(shown.brightness * 100)}%</span>
        </span>
        <input
          type="range"
          min={1}
          max={100}
          value={Math.max(1, Math.round(shown.brightness * 100))}
          className={styles.slider}
          style={{ background: `linear-gradient(to right, #333, ${lightToCss(shown)})` }}
          onChange={(event) => change({ brightness: Number(event.target.value) / 100 })}
        />
      </label>

      {capabilities.colour && (
        <div className={styles.control}>
          <span className={styles.controlLabel}>
            Colour <span className={styles.value}>{isWhite ? 'white' : `hue ${Math.round(shown.hue)}°`}</span>
          </span>
          <ColourWheel
            hue={shown.hue}
            saturation={shown.saturation}
            onChange={(colour) => change(colour)}
          />
        </div>
      )}

      <label className={styles.control}>
        <span className={styles.controlLabel}>
          Warmth <span className={styles.value}>{isWhite ? `${shown.kelvin}K` : 'tap to go white'}</span>
        </span>
        <input
          type="range"
          min={capabilities.kelvin_min}
          max={capabilities.kelvin_max}
          step={50}
          value={shown.kelvin}
          className={styles.slider}
          style={{ background: `linear-gradient(to right, ${warmthStops})` }}
          onChange={(event) => change({ kelvin: Number(event.target.value), saturation: 0 })}
        />
        <span className={styles.ends}>
          <span>warm</span>
          <span>cool</span>
        </span>
      </label>

      {failed && <p className={styles.unreachable}>{failed}</p>}
    </section>
  );
}
