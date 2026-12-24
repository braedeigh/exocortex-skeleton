/**
 * ClearingGlass.tsx — the scene: a round glass you look into, with the cast
 * living inside it.
 *
 * What is in the picture, and what each thing is reading:
 *
 *   the sky and the sun   the real hour, against today's sunrise and sunset
 *                         for the owner's place (theme/solar.ts)
 *   each fairy            its own history of being called (fairyLife.ts:
 *                         recency -> glow, total -> size)
 *   the threads           one from the machine to each fairy, brighter the
 *                         more awake it is, with a pulse travelling along it
 *                         for any fairy called today
 *   the machine           a structure of metal and silicon rooted in the
 *                         middle; its light beats faster on a busier day
 *                         (tool calls made by all agents today)
 *   the pond              rings spread on it when the journal has been
 *                         written in today — more cards, more rings
 *   the beads on the rim  the last 28 days, one bead each, lit by how many
 *                         calls the cast answered that day
 *
 *   the net               by night the stars are joined into a net, and a
 *                         signal climbs to it from the machine's mast
 *   the motes             the meadow's breath: by day sugar drifts down from
 *                         the leaves into the soil, by night it rises back out
 *   the worm              out and travelling when the journal has been written
 *                         in today; curled up asleep when it hasn't
 *   the crickets          night only: one per night-crew cricket switched on
 *   the mushrooms         one per thing set down in the shed; they glow at night
 *   the grazer            a rare visitor on a timetable worked out from the
 *                         date and hour: it walks across, and the patch it
 *                         grazed lies flat, then grows back taller and greener
 *   the light             a soft glow that follows the pointer or finger and
 *                         goes out when it leaves
 *
 * `flipped` turns the inside of the glass upside down, roots up.
 *
 * The shrub with cupped leaves, the waterweed by the pond, the grass and the
 * stars are scenery: they read nothing.
 *
 * The drawing is SVG; the names and the tap targets are ordinary buttons laid
 * over it, so they stay a readable size on a phone however small the glass.
 *
 * Touches: fairyLife.ts (every number), FairyForm.tsx (the fairies' own
 * drawings), ClearingGlass.module.css (all the motion).
 */
import { useMemo, useRef, type PointerEvent } from 'react';
import { lerpColor, localTimeInputs, sunTimesFromDay } from '../../theme';
import type { FairyCast } from './api';
import { FairyForm } from './FairyForm';
import { BOARD, GLASS, GRAZER_CROSSING_MINUTES, LIGHT_AT, PLAIN_HUE, grazerAt, regrowth, groundY, growth, placeFairies, ringBeads, signature, skyAt, wakeOf } from './fairyLife';
import styles from './ClearingGlass.module.css';

interface Props {
  cast: FairyCast;
  /** The clock the sky is drawn for. Passed in so the page can tick it. */
  now: Date;
  selected: string | null;
  onSelect: (key: string | null) => void;
  showNames: boolean;
  /** True when the owner's device asks for less motion: everything holds still. */
  still: boolean;
  /** Turn the inside of the glass upside down: soil above, sky below. */
  flipped: boolean;
}

/** A repeatable scatter: the same "random" numbers every time, so the stars
 * and the grass don't jump about between redraws. */
function scatter(count: number, seed: number): number[] {
  const values: number[] = [];
  let state = seed;
  for (let index = 0; index < count; index++) {
    state = (state * 16807) % 2147483647;
    values.push(state / 2147483647);
  }
  return values;
}

const MACHINE_X = GLASS.x;
const POND = { left: 186, right: 296 };
const SHRUB_X = 712;

/** The worm's road through the soil: one long loop, clear of the stone. */
const WORM_ROAD = 'M170,720 C260,690 330,740 300,800 C270,860 420,900 520,880 C640,856 700,900 780,820 C850,750 760,700 680,720 C600,740 560,700 480,716 C380,736 300,676 170,720 Z';
/** Where crickets sit in the grass and mushrooms come up, left to right. */
const CRICKET_SPOTS = [452, 548, 642, 668, 742, 772, 868, 474];
const MUSHROOM_SPOTS = [130, 144, 116, 172, 104, 158, 180];

export function ClearingGlass({ cast, now, selected, onSelect, showNames, still, flipped }: Props) {
  // The light that follows the pointer: its place is written straight onto
  // the element as two CSS variables, so moving it redraws nothing else.
  const lightRef = useRef<HTMLDivElement>(null);
  const followPointer = (event: PointerEvent<HTMLDivElement>) => {
    const light = lightRef.current;
    if (!light) return;
    const box = event.currentTarget.getBoundingClientRect();
    light.style.setProperty('--light-x', `${event.clientX - box.left}px`);
    light.style.setProperty('--light-y', `${event.clientY - box.top}px`);
    light.style.opacity = '1';
  };
  const dropLight = () => {
    if (lightRef.current) lightRef.current.style.opacity = '0';
  };

  // The sky: how light it is and where the sun or moon sits, from the clock.
  const sky = useMemo(() => {
    const { hour, dayOfYear } = localTimeInputs(now);
    const { sunrise, sunset } = sunTimesFromDay(dayOfYear);
    return skyAt(hour, sunrise, sunset);
  }, [now]);
  const skyTop = lerpColor('#0b0a22', '#1c4a70', sky.day);
  const skyLow = lerpColor(lerpColor('#2b2452', '#6aa39c', sky.day), '#c9706f', sky.twilight * 0.55);

  const places = useMemo(() => placeFairies(cast.fairies), [cast.fairies]);
  const beads = useMemo(() => ringBeads(), []);
  const busiestDay = Math.max(1, ...cast.ring);

  const stars = useMemo(() => {
    const numbers = scatter(120, 41);
    return Array.from({ length: 40 }, (_, index) => ({
      x: 90 + numbers[index * 3] * 820,
      y: 90 + numbers[index * 3 + 1] * 430,
      size: 1.2 + numbers[index * 3 + 2] * 2,
    }));
  }, []);
  // The net: each star joined to its two nearest neighbours.
  const net = useMemo(() => {
    const lines: Array<{ key: string; d: string }> = [];
    stars.forEach((star, index) => {
      const nearest = stars
        .map((other, otherIndex) => ({ otherIndex, distance: Math.hypot(other.x - star.x, other.y - star.y) }))
        .filter((entry) => entry.otherIndex !== index)
        .sort((a, b) => a.distance - b.distance)
        .slice(0, 2);
      for (const { otherIndex } of nearest) {
        const key = [index, otherIndex].sort((a, b) => a - b).join('-');
        if (!lines.some((line) => line.key === key)) {
          lines.push({ key, d: `M${star.x.toFixed(0)},${star.y.toFixed(0)} L${stars[otherIndex].x.toFixed(0)},${stars[otherIndex].y.toFixed(0)}` });
        }
      }
    });
    return lines;
  }, [stars]);
  // The motes of the meadow's breath: where each starts, and when.
  const motes = useMemo(() => {
    const numbers = scatter(60, 53);
    return Array.from({ length: 18 }, (_, index) => ({
      x: 120 + numbers[index * 3] * 760,
      delay: numbers[index * 3 + 1] * 9,
      seconds: 7 + numbers[index * 3 + 2] * 5,
    }));
  }, []);
  const grass = useMemo(() => {
    const numbers = scatter(140, 7);
    return Array.from({ length: 70 }, (_, index) => {
      const x = 84 + index * 12 + numbers[index * 2] * 8;
      const inPond = x > POND.left - 4 && x < POND.right + 4;
      return { x, height: inPond ? 0 : 10 + numbers[index * 2 + 1] * 20, bend: numbers[index] * 12 - 6 };
    }).filter((blade) => blade.height > 0);
  }, []);

  // What the soil is made of, to look at: fine pale threads wandering through
  // it and a scatter of small stones. Scenery; the same every time.
  const soilLife = useMemo(() => {
    const numbers = scatter(400, 19);
    const hyphae = Array.from({ length: 16 }, (_, index) => {
      let x = 110 + numbers[index * 9] * 780;
      let y = 660 + numbers[index * 9 + 1] * 200;
      let path = `M${x.toFixed(0)},${y.toFixed(0)}`;
      for (let step = 0; step < 4; step++) {
        const dx = (numbers[index * 9 + 2 + step] - 0.5) * 150;
        const dy = (numbers[index * 9 + 6 - step] - 0.35) * 70;
        path += ` q${(dx / 2).toFixed(0)},${(dy / 2 + 9).toFixed(0)} ${dx.toFixed(0)},${dy.toFixed(0)}`;
        x += dx;
        y += dy;
      }
      return path;
    });
    const pebbles = Array.from({ length: 22 }, (_, index) => ({
      x: 100 + numbers[200 + index * 3] * 800,
      y: 650 + numbers[201 + index * 3] * 250,
      size: 3 + numbers[202 + index * 3] * 7,
    }));
    return { hyphae, pebbles };
  }, []);

  // The soil's outline: along the mound, dipping for the pond's basin.
  const soil = useMemo(() => {
    let path = `M40,${groundY(40)}`;
    let dug = false;
    for (let x = 60; x <= 960; x += 20) {
      if (x > POND.left && !dug) {
        path += ` L${POND.left},${groundY(POND.left)} Q${(POND.left + POND.right) / 2},${groundY(240) + 56} ${POND.right},${groundY(POND.right)}`;
        dug = true;
      }
      if (x > POND.left && x < POND.right) continue;
      path += ` L${x},${groundY(x)}`;
    }
    return `${path} L960,1000 L40,1000 Z`;
  }, []);

  // The pond's rings: one per three journal cards written today, up to six.
  const rings = Math.min(6, Math.ceil(cast.ground.cards_today / 3));
  // The machine's beat: ten seconds on a silent day, quickening to three as
  // the day's tool calls pass a thousand.
  const beatSeconds = 10 - 7 * Math.min(1, cast.ground.calls_today / 1000);
  const machineY = groundY(MACHINE_X);
  const rootY = machineY + 62;
  const pondY = groundY(240) + 6;
  const night = 1 - sky.day;
  const mastTop = { x: MACHINE_X, y: machineY - 152 };
  // The three stars nearest above the mast: where its signal joins the net.
  const uplinks = [...stars]
    .filter((star) => star.y < mastTop.y - 40)
    .sort((a, b) => Math.hypot(a.x - mastTop.x, a.y - mastTop.y) - Math.hypot(b.x - mastTop.x, b.y - mastTop.y))
    .slice(0, 3);
  const wormOut = cast.ground.cards_today > 0;
  // The pond's water, as one shape: drawn once, and used again as the edge
  // that light in the water can't cross.
  const pondWater = `M${POND.left + 3},${groundY(POND.left) + 3} Q${(POND.left + POND.right) / 2},${groundY(240) + 52} ${POND.right - 3},${groundY(POND.right) + 3} Z`;
  // An orb over the pond, if the cast has one: it lights the water it dips into.
  const pondOrb = cast.fairies.find((fairy) => fairy.form === 'orb' && places[fairy.key].x > POND.left && places[fairy.key].x < POND.right);
  const pondOrbAwake = pondOrb ? !['asleep', 'unmet'].includes(wakeOf(pondOrb.hours_ago, pondOrb.retired).state) : false;
  // The grazer: whether it is crossing now, or has left a patch behind.
  const grazer = useMemo(() => grazerAt(now), [now]);
  // Its road: along the top of the soil, edge to edge. Kept per visit, with
  // how far in it already was when the page first saw it, so the walk
  // carries on from the right place and is not restarted every minute.
  const grazerWalk = useMemo(() => {
    if (!grazer?.crossing) return null;
    let road = '';
    for (let x = 70; x <= 930; x += 43) road += `${road ? ' L' : 'M'}${x},${groundY(x).toFixed(1)}`;
    return { road, startedSecondsAgo: grazer.crossing.seconds };
    // Only a new visit makes a new walk.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [grazer?.visit, Boolean(grazer?.crossing)]);
  const patch = grazer?.patch ?? null;
  const toPercent = (value: number) => `${(((flipped ? BOARD - value : value) + 20) / (BOARD + 40)) * 100}%`;

  return (
    <div className={`${styles.glass} ${still ? styles.still : ''}`} onPointerMove={followPointer} onPointerLeave={dropLight} onPointerUp={(event) => { if (event.pointerType !== 'mouse') dropLight(); }}>
      <svg viewBox={`-20 -20 ${BOARD + 40} ${BOARD + 40}`} className={styles.scene} role="img" aria-label={`${cast.title}: ${cast.fairies.length} fairies`}>
        <defs>
          <clipPath id="fairy-glass">
            <circle cx={GLASS.x} cy={GLASS.y} r={GLASS.radius} />
          </clipPath>
          <linearGradient id="fairy-sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={skyTop} />
            <stop offset="0.62" stopColor={skyLow} />
          </linearGradient>
          <linearGradient id="fairy-soil" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0.58" stopColor="#33221c" />
            <stop offset="1" stopColor="#0e090b" />
          </linearGradient>
          <radialGradient id="fairy-sun">
            <stop offset="0" stopColor="#fff6d0" />
            <stop offset="0.25" stopColor="#ffe08a" stopOpacity="0.9" />
            <stop offset="1" stopColor="#ffc860" stopOpacity="0" />
          </radialGradient>
          <radialGradient id="fairy-moon">
            <stop offset="0" stopColor="#f4f6ff" />
            <stop offset="0.3" stopColor="#dfe6ff" stopOpacity="0.7" />
            <stop offset="1" stopColor="#c8d2ff" stopOpacity="0" />
          </radialGradient>
          <clipPath id="fairy-pond">
            <path d={pondWater} />
          </clipPath>
          {pondOrb ? (
            <radialGradient id="fairy-pondlight" gradientUnits="userSpaceOnUse" cx={places[pondOrb.key].x} cy={pondY} r={72}>
              <stop offset="0" stopColor="#fffdf0" stopOpacity="0.9" />
              <stop offset="0.2" stopColor={pondOrb.hue || PLAIN_HUE} stopOpacity="0.6" />
              <stop offset="0.55" stopColor={pondOrb.hue || PLAIN_HUE} stopOpacity="0.2" />
              <stop offset="1" stopColor={pondOrb.hue || PLAIN_HUE} stopOpacity="0" />
            </radialGradient>
          ) : null}
          <radialGradient id="fairy-rim" cx="0.3" cy="0.22" r="0.95">
            <stop offset="0" stopColor="#ffffff" stopOpacity="0.85" />
            <stop offset="0.45" stopColor="#bcd0ff" stopOpacity="0.4" />
            <stop offset="1" stopColor="#8fa0d8" stopOpacity="0.55" />
          </radialGradient>
          {cast.fairies.map((fairy) => (
            <radialGradient key={fairy.key} id={`fairy-glow-${fairy.key}`}>
              <stop offset="0" stopColor={fairy.hue || PLAIN_HUE} stopOpacity="0.85" />
              <stop offset="0.4" stopColor={fairy.hue || PLAIN_HUE} stopOpacity="0.28" />
              <stop offset="1" stopColor={fairy.hue || PLAIN_HUE} stopOpacity="0" />
            </radialGradient>
          ))}
        </defs>

        {/* The ring of beads: 28 days in four sevens, lit by that day's calls. */}
        <g>
          {beads.map((bead, index) =>
            bead.day === null ? (
              <circle key={index} cx={bead.x} cy={bead.y} r={11} className={styles.cornerBead} />
            ) : (
              <g key={index}>
                <circle cx={bead.x} cy={bead.y} r={7.5} className={styles.dayBead} />
                <circle cx={bead.x} cy={bead.y} r={7.5} className={styles.dayBeadLit} opacity={cast.ring[bead.day] ? 0.3 + 0.7 * (cast.ring[bead.day] / busiestDay) : 0} />
                {bead.day === 27 ? <circle cx={bead.x} cy={bead.y} r={12.5} className={styles.todayBead} /> : null}
              </g>
            ),
          )}
        </g>

        <g clipPath="url(#fairy-glass)">
         <g transform={flipped ? `rotate(180 ${GLASS.x} ${GLASS.y})` : undefined}>
          <rect x={0} y={0} width={BOARD} height={BOARD} fill="url(#fairy-sky)" />
          {/* The net: the stars joined up, and the mast's signal climbing to it. */}
          <g opacity={0.04 + 0.3 * night}>
            {net.map((line) => (
              <path key={line.key} d={line.d} className={styles.netLine} />
            ))}
          </g>
          <g opacity={0.15 + 0.6 * night}>
            {uplinks.map((star, index) => {
              const d = `M${mastTop.x},${mastTop.y} L${star.x.toFixed(0)},${star.y.toFixed(0)}`;
              return (
                <g key={index}>
                  <path d={d} className={styles.netLine} />
                  <path d={d} className={styles.uplink} style={{ animationDelay: `${index * 1.7}s` }} />
                </g>
              );
            })}
          </g>
          <g opacity={1 - sky.day}>
            {stars.map((star, index) => (
              <circle key={index} cx={star.x} cy={star.y} r={star.size} fill="#f3f1ff" className={index % 3 === 0 ? styles.twinkle : undefined} style={{ animationDelay: `${(index % 7) * 0.9}s` }} />
            ))}
          </g>
          {/* The sun by day, the moon by night, on one arc across the sky. */}
          <circle cx={sky.light.x} cy={sky.light.y} r={sky.light.isSun ? 120 : 80} fill={sky.light.isSun ? 'url(#fairy-sun)' : 'url(#fairy-moon)'} />
          <circle cx={sky.light.x} cy={sky.light.y} r={sky.light.isSun ? 24 : 18} fill={sky.light.isSun ? '#fff3c4' : '#eef1ff'} />

          {/* The forcefield: two faint rings turning slowly inside the glass. */}
          <circle cx={GLASS.x} cy={GLASS.y} r={GLASS.radius - 26} className={`${styles.field} ${styles.fieldOne}`} />
          <circle cx={GLASS.x} cy={GLASS.y} r={GLASS.radius - 58} className={`${styles.field} ${styles.fieldTwo}`} />

          {/* The beams: from the machine's mast to each fairy in the air. */}
          <g>
            {cast.fairies.map((fairy) => {
              const place = places[fairy.key];
              if (place.rooted || place.y > groundY(place.x)) return null;
              const wake = wakeOf(fairy.hours_ago, fairy.retired);
              const live = wake.state === 'here' || wake.state === 'awake';
              const d = `M${MACHINE_X},${machineY - 150} Q${(MACHINE_X + place.x) / 2},${Math.min(machineY - 150, place.y) - 40} ${place.x},${place.y}`;
              return (
                <g key={fairy.key}>
                  <path d={d} className={styles.beam} stroke={fairy.hue || PLAIN_HUE} opacity={0.08 + 0.3 * wake.glow} />
                  {live ? <path d={d} className={styles.pulse} stroke={fairy.hue || PLAIN_HUE} /> : null}
                </g>
              );
            })}
          </g>

          {/* The shrub with cupped leaves that catch water. Scenery. */}
          <g transform={`translate(${SHRUB_X},${groundY(SHRUB_X)})`}>
            <path d="M0,0 Q-6,-40 -30,-66 M0,0 Q2,-50 8,-92 M0,0 Q14,-36 40,-58 M-14,-34 Q-30,-36 -44,-30 M5,-56 Q22,-64 30,-80" fill="none" stroke="#3f6b58" strokeWidth={4} strokeLinecap="round" />
            {[[-30, -66], [8, -92], [40, -58], [-44, -30], [30, -80]].map(([x, y], index) => (
              <g key={index} transform={`translate(${x},${y})`}>
                <path d="M-15,-6 Q0,16 15,-6 Q0,2 -15,-6 Z" fill="#4f8f74" />
                <path d="M-9,-3 Q0,6 9,-3 Z" fill="#bfe6ff" opacity={0.75} />
              </g>
            ))}
          </g>

          {/* The soil, with the pond's basin cut into it. */}
          <path d={soil} fill="url(#fairy-soil)" />
          <g>
            {soilLife.pebbles.map((pebble, index) => (
              <ellipse key={index} cx={pebble.x} cy={pebble.y} rx={pebble.size} ry={pebble.size * 0.66} className={styles.pebble} />
            ))}
            {soilLife.hyphae.map((path, index) => (
              <path key={index} d={path} className={styles.hypha} />
            ))}
          </g>
          <path d={pondWater} fill="#3d6f97" opacity={0.9} />
          {/* Light in the water: where the orb goes in, the water itself
              brightens — strongest at that spot on the surface, thinning with
              distance and depth, and stopping at the pond's banks. It comes up
              while the orb is in and fades after it lifts. */}
          {pondOrb ? (
            <g clipPath="url(#fairy-pond)">
              <rect
                x={POND.left - 10}
                y={pondY - 30}
                width={POND.right - POND.left + 20}
                height={110}
                fill="url(#fairy-pondlight)"
                className={pondOrbAwake && !still ? styles.waterGlow : styles.waterGlowResting}
              />
            </g>
          ) : null}
          <path d={`M${POND.left + 6},${pondY - 1} L${POND.right - 6},${pondY - 1}`} stroke="#bfe0ff" strokeWidth={1.6} opacity={0.5} />
          {Array.from({ length: rings }, (_, index) => (
            <ellipse key={index} cx={(POND.left + POND.right) / 2} cy={pondY} rx={8} ry={2.4} className={styles.ripple} style={{ animationDelay: `${index * 1.1}s` }} />
          ))}
          <g>
            {grass.map((blade, index) => (
              (() => {
                // Inside a grazed patch the grass is flat, then tall and bright, then ordinary.
                const grazed = patch !== null && Math.abs(blade.x - patch.x) < 46;
                const height = blade.height * (grazed ? regrowth(patch.age) : 1);
                const lush = grazed && patch.age > 0.3;
                return (
                  <path key={index} d={`M${blade.x},${groundY(blade.x) + 2} q${blade.bend / 2},${-height / 2} ${blade.bend},${-height}`} className={`${styles.blade} ${lush ? styles.bladeLush : ''}`} />
                );
              })()
            ))}
          </g>

          {/* What the grazer left: a pat that fades as the patch takes it up. */}
          {patch ? (
            <ellipse cx={patch.x} cy={groundY(patch.x) + 1} rx={13} ry={4.5} fill="#2a1d14" opacity={Math.max(0, 0.9 - patch.age * 1.6)} />
          ) : null}

          {/* The grazer, walking its road across the top of the soil. */}
          {grazerWalk && grazer?.crossing ? (
            <g key={grazer.visit}>
              {still ? null : (
                <animateMotion dur={`${GRAZER_CROSSING_MINUTES * 60}s`} begin={`${-grazerWalk.startedSecondsAgo}s`} fill="freeze" path={grazerWalk.road} />
              )}
              <g transform={still ? `translate(${70 + 860 * grazer.crossing.progress},${groundY(70 + 860 * grazer.crossing.progress)})` : undefined}>
                <g className={styles.grazerLegsA}>
                  <path d="M-20,-30 L-23,0 M14,-30 L11,0" className={styles.grazerLeg} />
                </g>
                <g className={styles.grazerLegsB}>
                  <path d="M-13,-30 L-10,0 M21,-30 L24,0" className={styles.grazerLeg} />
                </g>
                <ellipse cx={0} cy={-40} rx={29} ry={14} className={styles.grazerBody} />
                <path d="M22,-46 Q34,-62 38,-70 L46,-66 Q42,-52 30,-36 Z" className={styles.grazerBody} />
                <path d="M36,-72 Q44,-80 54,-70 Q58,-64 50,-62 L40,-62 Z" className={styles.grazerBody} />
                <path d="M40,-76 Q36,-94 46,-100 M40,-86 L32,-92 M44,-76 Q46,-90 56,-94" className={styles.grazerHorn} />
                <path d="M-28,-44 Q-36,-40 -34,-30" className={styles.grazerHorn} />
                <circle cx={48} cy={-68} r={1.8} fill="#f4ecd8" />
              </g>
            </g>
          ) : null}

          {/* The waterweed out of the water at the pond's edge: a clump of
              jointed stems, like a cactus that hangs from a branch. Scenery. */}
          <g transform={`translate(${POND.right - 6},${groundY(POND.right) + 4})`}>
            {['M0,0 Q-10,-34 -30,-30 Q-40,-26 -42,-10', 'M0,0 Q-2,-44 14,-50 Q26,-52 30,-34', 'M0,0 Q8,-26 26,-22 Q36,-18 38,-4', 'M0,0 Q-6,-22 -16,-48', 'M0,0 Q4,-30 6,-64'].map((stem, index) => (
              <g key={index}>
                <path d={stem} className={styles.weed} />
                <path d={stem} className={styles.weedJoint} />
              </g>
            ))}
          </g>

          {/* The mushrooms: one per thing set down in the shed. They glow at night. */}
          <g>
            {MUSHROOM_SPOTS.slice(0, Math.min(MUSHROOM_SPOTS.length, cast.ground.shed_count)).map((x, index) => {
              const tall = 12 + (index % 3) * 5;
              return (
                <g key={x} transform={`translate(${x},${groundY(x) + 2})`}>
                  <circle cy={-tall} r={20} fill="#9dffd9" opacity={0.28 * night} />
                  <path d={`M0,0 L0,${-tall}`} stroke="#e9dfc8" strokeWidth={3} strokeLinecap="round" />
                  <path d={`M-9,${-tall} Q0,${-tall - 13} 9,${-tall} Z`} fill={lerpColor('#d9c7a6', '#b9ffe4', night)} />
                </g>
              );
            })}
          </g>

          {/* The crickets: out at night, one per night-crew cricket switched on. */}
          <g opacity={night}>
            {CRICKET_SPOTS.slice(0, Math.min(CRICKET_SPOTS.length, cast.ground.crickets_on)).map((x, index) => (
              <g key={x} transform={`translate(${x},${groundY(x) - 5})`}>
                <ellipse rx={7} ry={3.4} fill="#b7c493" />
                <path d="M-4,0 L-10,-8 L-13,2 M5,-2 L10,-9 M6,-2 L13,-6" fill="none" stroke="#b7c493" strokeWidth={1.4} strokeLinecap="round" />
                <path d="M2,-12 q6,-5 12,0 M0,-18 q8,-8 16,0" className={styles.chirp} style={{ animationDelay: `${index * 0.8}s` }} />
              </g>
            ))}
          </g>

          {/* The meadow's breath: sugar drifting down into the soil by day,
              rising back out of it by night. */}
          <g>
            {motes.map((mote, index) => (
              <circle
                key={index}
                cx={mote.x}
                cy={groundY(mote.x)}
                r={2.6}
                className={sky.day >= 0.5 ? styles.moteDown : styles.moteUp}
                style={{ animationDuration: `${mote.seconds}s`, animationDelay: `${-mote.delay}s` }}
              />
            ))}
          </g>

          {/* The worm: travelling its road when the journal has been written
              in today, curled up when it hasn't. */}
          {wormOut && !still ? (
            <g>
              {Array.from({ length: 9 }, (_, index) => (
                <circle key={index} r={index === 0 ? 6.2 : 5.4 - index * 0.25} fill={index === 0 ? '#f6c4bc' : '#dd9a96'}>
                  <animateMotion dur="150s" begin={`${-60 + index * 0.55}s`} repeatCount="indefinite" path={WORM_ROAD} />
                </circle>
              ))}
            </g>
          ) : (
            <g transform="translate(620,770)">
              <path d="M0,0 q10,-12 20,0 q-8,14 -18,8 q-8,-8 2,-14" fill="none" stroke="#dd9a96" strokeWidth={9} strokeLinecap="round" opacity={0.85} />
              <circle cx={4} cy={-6} r={5.6} fill="#f6c4bc" />
            </g>
          )}

          {/* The threads: under the soil, from the machine's root to each rooted or buried fairy. */}
          <g>
            {cast.fairies.map((fairy) => {
              const place = places[fairy.key];
              const under = place.y > groundY(place.x);
              if (!place.rooted && !under) return null;
              const wake = wakeOf(fairy.hours_ago, fairy.retired);
              const live = wake.state === 'here' || wake.state === 'awake';
              const endY = under ? place.y - 20 : place.y + 10;
              const d = `M${MACHINE_X},${rootY} Q${(MACHINE_X + place.x) / 2},${Math.max(rootY, endY) + 70} ${place.x},${endY}`;
              return (
                <g key={fairy.key}>
                  <path d={d} className={styles.thread} stroke={fairy.hue || PLAIN_HUE} opacity={0.12 + 0.5 * wake.glow} />
                  {live ? <path d={d} className={styles.pulse} stroke={fairy.hue || PLAIN_HUE} /> : null}
                </g>
              );
            })}
          </g>

          {/* The machine: metal and silicon, rooted in the middle. */}
          <g transform={`translate(${MACHINE_X},${machineY})`}>
            <path d="M-16,4 Q-34,34 -60,52 M16,4 Q34,34 62,48 M0,4 L0,62 M-6,30 Q-22,58 -18,86 M6,30 Q20,60 24,90" className={styles.metalRoot} />
            <path d="M-30,2 L-12,-56 M30,2 L12,-56 M0,2 L0,-56 M-22,-24 L22,-24" className={styles.metal} />
            <path d="M0,-108 L24,-94 L24,-66 L0,-52 L-24,-66 L-24,-94 Z" className={styles.chip} />
            <path d="M-12,-88 L12,-88 M-12,-80 L4,-80 L4,-70 M12,-80 L12,-70 M-12,-72 L-4,-72" className={styles.trace} />
            <circle cx={0} cy={-80} r={34} className={styles.heartHalo} style={{ animationDuration: `${beatSeconds}s` }} />
            <circle cx={0} cy={-80} r={5.5} className={styles.heart} style={{ animationDuration: `${beatSeconds}s` }} />
            <path d="M0,-108 L0,-150" className={styles.metal} />
            <circle cx={0} cy={-152} r={4.5} fill="#dff6ff" />
            <path d="M-16,-160 Q0,-176 16,-160 M-26,-168 Q0,-194 26,-168" className={styles.signal} style={{ animationDuration: `${beatSeconds}s` }} />
          </g>

          {/* The cast. Each one: its glow, then its own drawing. */}
          {cast.fairies.map((fairy) => {
            const place = places[fairy.key];
            const wake = wakeOf(fairy.hours_ago, fairy.retired);
            const size = growth(fairy.visits);
            const mark = signature(fairy.key);
            const moving = !still && wake.state !== 'asleep' && wake.state !== 'unmet';
            const light = LIGHT_AT[fairy.form] ?? { x: 0, y: 0 };
            // The sunflower leans toward the light by day; overnight it turns
            // back to face where the sun will rise (the left).
            const lean = sky.light.isSun ? Math.max(-1, Math.min(1, (sky.light.x - place.x) / 420)) : -0.8;
            const flock = fairy.days.reduce((sum, count) => sum + count, 0);
            return (
              <g key={fairy.key} transform={`translate(${place.x},${place.y}) scale(${size})`}>
                <circle
                  cx={light.x}
                  cy={light.y}
                  r={86}
                  fill={`url(#fairy-glow-${fairy.key})`}
                  opacity={wake.glow}
                  className={moving ? styles[`flash${mark.pattern}`] : undefined}
                  style={{ animationDuration: `${mark.seconds}s`, animationDelay: `${mark.delay}s` }}
                />
                {wake.state === 'here' ? <circle cx={light.x} cy={light.y} r={46} className={styles.hereRing} stroke={fairy.hue || PLAIN_HUE} /> : null}
                {selected === fairy.key ? <circle cx={light.x} cy={light.y} r={64} className={styles.chosenRing} /> : null}
                <g opacity={0.6 + 0.4 * wake.glow} className={wake.glow < 0.3 ? styles.faded : undefined}>
                  <FairyForm form={fairy.form} hue={fairy.hue || PLAIN_HUE} glow={wake.glow} moving={moving} lean={lean} flock={flock} />
                </g>
              </g>
            );
          })}
         </g>
        </g>

        {/* The glass itself: a rim and one soft highlight. */}
        <circle cx={GLASS.x} cy={GLASS.y} r={GLASS.radius} fill="none" stroke="url(#fairy-rim)" strokeWidth={7} />
        <path d={`M${GLASS.x - 330},${GLASS.y - 230} A404,404 0 0 1 ${GLASS.x - 150},${GLASS.y - 374}`} fill="none" stroke="#fff" strokeWidth={9} strokeLinecap="round" opacity={0.16} />
      </svg>

      {/* The light that follows the pointer, and goes out when it leaves. */}
      <div ref={lightRef} className={styles.followLight} />

      {/* The names and tap targets: ordinary buttons laid over the drawing. */}
      <div className={styles.names}>
        {cast.fairies.map((fairy) => {
          const place = places[fairy.key];
          const size = growth(fairy.visits);
          const light = LIGHT_AT[fairy.form] ?? { x: 0, y: 0 };
          return (
            <div key={fairy.key}>
              <button
                type="button"
                className={styles.target}
                style={{ left: toPercent(place.x + light.x * size), top: toPercent(place.y + light.y * size) }}
                aria-label={`${fairy.name}, ${wakeOf(fairy.hours_ago, fairy.retired).words}`}
                aria-pressed={selected === fairy.key}
                onClick={() => onSelect(selected === fairy.key ? null : fairy.key)}
              />
              {showNames ? (
                <span
                  className={`${styles.name} ${selected === fairy.key ? styles.nameChosen : ''}`}
                  style={{ left: toPercent(place.x), top: toPercent(place.y + place.labelDy * (place.rooted ? 1 : size)) }}
                >
                  {fairy.name}
                </span>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}
