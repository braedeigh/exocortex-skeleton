/**
 * FairyForm.tsx — the drawings. One small SVG picture per kind of fairy.
 *
 * Each form is drawn around its own (0, 0): rooted forms stand with their
 * base there (the soil line), hovering forms are centred on it. The scene
 * (ClearingGlass.tsx) moves each one to its place and hands it three things
 * that come from the fairy's real history: its colour, how strongly it glows
 * (0..1, from how recently it was called) and whether it is moving at all.
 * One form is centred differently: the orb's (0, 0) is the water it touches.
 *
 * The forms are a fixed library; which fairy gets which is the owner's
 * choice, kept in the data folder's fairy_cast.json. A fairy nobody has
 * dressed gets `wisp`, a plain light.
 *
 * Every form carries a short silver trace with two dots — a seam of circuit
 * on a living thing.
 */
import type { ReactNode } from 'react';
import styles from './ClearingGlass.module.css';

export interface FormProps {
  hue: string;
  /** 0..1 — how awake it is. Dims the colour and the glow. */
  glow: number;
  /** False for a fairy at rest, or when the owner asked for less motion. */
  moving: boolean;
  /** For the sunflower only: how far to lean toward the light, -1 (left) to 1. */
  lean?: number;
  /** For the feather only: how many birds are out (calls in the last 28 days). */
  flock?: number;
}

const SILVER = '#cdd6e6';

/** The seam of circuit: a short silver trace with a dot at each end. */
function Seam({ path, from, to }: { path: string; from: [number, number]; to: [number, number] }) {
  return (
    <g opacity={0.8}>
      <path d={path} fill="none" stroke={SILVER} strokeWidth={1.6} strokeLinecap="round" />
      <circle cx={from[0]} cy={from[1]} r={2.6} fill={SILVER} />
      <circle cx={to[0]} cy={to[1]} r={2.6} fill={SILVER} />
    </g>
  );
}

/** A stone in the soil with a needle that points down. */
function Stone({ hue }: FormProps) {
  return (
    <g>
      <path d="M-40,8 L-26,-22 L6,-32 L34,-16 L42,10 L22,28 L-18,30 Z" fill="#54463f" stroke="#8a7667" strokeWidth={2} strokeLinejoin="round" />
      <path d="M-26,-22 L-4,-4 L6,-32 M-4,-4 L42,10 M-4,-4 L-18,30" fill="none" stroke="#6d5d52" strokeWidth={1.4} />
      <circle cx={0} cy={0} r={13} fill="none" stroke={hue} strokeWidth={1.6} opacity={0.7} />
      <path d="M0,-12 L6,2 L0,44 L-6,2 Z" fill={hue} />
      <path d="M0,-12 L6,2 L-6,2 Z" fill="#fff" opacity={0.55} />
      <Seam path="M-30,14 L-16,14 L-10,20" from={[-30, 14]} to={[-10, 20]} />
    </g>
  );
}

/** A clump of grass with one new shoot coming up from its root. */
function Shoot({ hue, moving }: FormProps) {
  return (
    <g>
      <g className={moving ? styles.sway : undefined}>
        <path d="M0,0 Q-6,-40 -22,-72" fill="none" stroke="#4f8a55" strokeWidth={5} strokeLinecap="round" />
        <path d="M0,0 Q4,-52 0,-92" fill="none" stroke="#5c9c5c" strokeWidth={5} strokeLinecap="round" />
        <path d="M0,0 Q8,-30 20,-50" fill="none" stroke="#4f8a55" strokeWidth={4} strokeLinecap="round" />
      </g>
      <path d="M0,10 Q-14,22 -24,40 M0,10 Q4,30 -2,48 M0,10 Q14,24 12,44" fill="none" stroke="#9c8a74" strokeWidth={1.6} strokeLinecap="round" opacity={0.7} />
      <path d="M0,10 Q22,14 26,-4 Q28,-28 38,-46" fill="none" stroke={hue} strokeWidth={4.5} strokeLinecap="round" />
      <circle cx={38} cy={-46} r={5} fill="#fff" opacity={0.85} />
      <Seam path="M-3,-30 L-3,-46 L3,-54" from={[-3, -30]} to={[3, -54]} />
    </g>
  );
}

/** Two seed leaves on a stem, with the roots and their company showing below. */
function Seedling({ hue, moving }: FormProps) {
  return (
    <g>
      <g fill="none" stroke={hue} strokeLinecap="round" opacity={0.55}>
        <path d="M0,4 Q-4,34 2,66" strokeWidth={2.2} />
        <path d="M-1,22 Q-20,30 -30,50 M1,30 Q20,38 26,60 M0,46 Q-12,58 -14,76" strokeWidth={1.4} />
      </g>
      <g fill={hue} opacity={0.75}>
        <circle cx={-36} cy={44} r={2.2} />
        <circle cx={32} cy={52} r={2.2} />
        <circle cx={-20} cy={70} r={1.8} />
        <circle cx={14} cy={76} r={1.8} />
        <circle cx={-10} cy={36} r={1.6} />
      </g>
      <g className={moving ? styles.sway : undefined}>
        <path d="M0,2 Q-3,-22 0,-44" fill="none" stroke="#5c9c5c" strokeWidth={4.5} strokeLinecap="round" />
        <path d="M0,-44 Q-30,-68 -40,-40 Q-20,-30 0,-44 Z" fill={hue} />
        <path d="M0,-44 Q30,-68 40,-40 Q20,-30 0,-44 Z" fill={hue} />
        <path d="M0,-44 Q-22,-52 -34,-42 M0,-44 Q22,-52 34,-42" fill="none" stroke="#1d4a36" strokeWidth={1.2} opacity={0.6} />
      </g>
      <Seam path="M2,-12 L10,-12 L10,-24" from={[2, -12]} to={[10, -24]} />
    </g>
  );
}

/** A feather, with the flock that brings it things circling it. */
function Feather({ hue, moving, flock = 0 }: FormProps) {
  const birds = Array.from({ length: Math.min(5, flock) }, (_, index) => index);
  return (
    <g>
      {birds.map((bird) => {
        const radius = 62 + bird * 9;
        return (
          <g key={bird} transform={`rotate(${bird * 72})`}>
            <g>
              {moving ? (
                <animateTransform attributeName="transform" type="rotate" from="0" to={bird % 2 ? '-360' : '360'} dur={`${11 + bird * 3}s`} repeatCount="indefinite" />
              ) : null}
              <path d={`M${radius - 8},-3 q4,-5 8,0 q4,-5 8,0`} fill="none" stroke="#f2f5ff" strokeWidth={2} strokeLinecap="round" opacity={0.9} />
            </g>
          </g>
        );
      })}
      <g className={moving ? styles.bob : undefined}>
        <path d="M-22,28 Q-36,-8 2,-34 Q22,-46 30,-50 Q32,-20 8,10 Q-8,26 -22,28 Z" fill={hue} opacity={0.92} />
        <path d="M-32,44 Q-4,4 30,-50" fill="none" stroke="#f7f9ff" strokeWidth={2.2} strokeLinecap="round" />
        <path d="M-14,16 L-24,4 M-4,4 L-18,-10 M6,-10 L-6,-24 M-10,22 L6,18 M0,8 L16,2 M10,-6 L24,-16" fill="none" stroke="#5f7fb8" strokeWidth={1.1} opacity={0.6} />
        <path d="M-32,44 L-38,54" fill="none" stroke="#2b2b3a" strokeWidth={3} strokeLinecap="round" />
        <Seam path="M-26,36 L-16,36 L-10,30" from={[-26, 36]} to={[-10, 30]} />
      </g>
    </g>
  );
}

/** One strand drawing fuel up to a flame. */
function Flame({ hue, moving }: FormProps) {
  return (
    <g>
      <path d="M0,10 Q-3,40 2,70 Q5,92 0,112" fill="none" stroke="#d9cdb8" strokeWidth={2.6} strokeLinecap="round" opacity={0.8} />
      <g className={moving ? styles.flicker : undefined}>
        <path d="M0,-50 Q26,-14 14,8 Q8,18 0,18 Q-8,18 -14,8 Q-26,-14 0,-50 Z" fill={hue} />
        <path d="M0,-24 Q12,-6 7,6 Q4,12 0,12 Q-4,12 -7,6 Q-12,-6 0,-24 Z" fill="#fff6d8" opacity={0.9} />
      </g>
      <Seam path="M2,40 L10,40 L10,54" from={[2, 40]} to={[10, 54]} />
    </g>
  );
}

/** One thread crossing between fixed strands, turning them into cloth. */
function Thread({ hue, moving }: FormProps) {
  const strands = [-30, -18, -6, 6, 18, 30];
  const rows = [-24, -12, 0, 12, 24];
  // The crossing thread goes over one strand and under the next, and turns
  // at each edge to come back along the row below.
  let weave = '';
  rows.forEach((row, index) => {
    const leftToRight = index % 2 === 0;
    const start = leftToRight ? -38 : 38;
    const step = leftToRight ? 12 : -12;
    weave += index === 0 ? `M${start},${row}` : ` Q${start + (leftToRight ? -9 : 9)},${row - 6} ${start},${row}`;
    for (let crossing = 0; crossing < 6; crossing++) {
      const lift = (crossing + index) % 2 === 0 ? -5 : 5;
      weave += ` q${step / 2},${lift} ${step},0`;
    }
    weave += ` l${step / 3},0`;
  });
  return (
    <g className={moving ? styles.bob : undefined}>
      {strands.map((x) => (
        <path key={x} d={`M${x},-38 L${x},38`} fill="none" stroke={SILVER} strokeWidth={1.8} strokeLinecap="round" opacity={0.7} />
      ))}
      <path d={weave} fill="none" stroke={hue} strokeWidth={3.2} strokeLinecap="round" strokeLinejoin="round" />
      <path d="M42,24 Q56,34 50,52" fill="none" stroke={hue} strokeWidth={2.4} strokeLinecap="round" />
      <path d="M46,50 L56,60" fill="none" stroke={SILVER} strokeWidth={3} strokeLinecap="round" />
      <circle cx={-30} cy={-38} r={2.6} fill={SILVER} />
      <circle cx={30} cy={38} r={2.6} fill={SILVER} />
    </g>
  );
}

/** A tall flower whose head leans toward wherever the light is. */
function Sunflower({ hue, moving, lean = 0 }: FormProps) {
  const top = -236;
  const tilt = lean * 34;
  const neck = lean * 26;
  const petals = Array.from({ length: 18 }, (_, index) => index * 20);
  return (
    <g>
      <path d={`M0,0 Q-10,${top / 2} ${neck * 0.4},${top + 30} Q${neck * 0.8},${top + 10} ${neck},${top}`} fill="none" stroke="#4f8a55" strokeWidth={7} strokeLinecap="round" />
      <path d="M-4,-78 Q-46,-108 -62,-78 Q-34,-62 -4,-78 Z" fill="#4f8a55" />
      <path d="M-3,-134 Q40,-166 58,-136 Q30,-118 -3,-134 Z" fill="#5c9c5c" />
      <Seam path="M-6,-36 L-14,-44 L-14,-58" from={[-6, -36]} to={[-14, -58]} />
      <g transform={`translate(${neck},${top}) rotate(${tilt})`}>
        <g className={moving ? styles.nod : undefined}>
          {petals.map((angle) => (
            <path key={angle} d="M0,-22 Q9,-44 0,-62 Q-9,-44 0,-22 Z" fill={hue} transform={`rotate(${angle})`} opacity={angle % 40 === 0 ? 1 : 0.86} />
          ))}
          <circle r={25} fill="#4a2f1c" />
          <circle r={25} fill="none" stroke="#7a4f24" strokeWidth={3} />
          <g fill="#8a5c2c">
            {Array.from({ length: 12 }, (_, index) => (
              <circle key={index} cx={Math.cos(index * 2.4) * (5 + index * 1.4)} cy={Math.sin(index * 2.4) * (5 + index * 1.4)} r={2} />
            ))}
          </g>
        </g>
      </g>
    </g>
  );
}

/** A point of light with two small wings: a pixie, mid-dart. */
function Spark({ hue, moving }: FormProps) {
  const body = (
    <g>
      <ellipse cx={-17} cy={-12} rx={15} ry={6} fill="#eaffff" opacity={0.45} transform="rotate(28 -17 -12)" className={moving ? styles.flutter : undefined} />
      <ellipse cx={17} cy={-12} rx={15} ry={6} fill="#eaffff" opacity={0.45} transform="rotate(-28 17 -12)" className={moving ? styles.flutter : undefined} />
      <path d="M0,-26 Q4,-4 26,0 Q4,4 0,26 Q-4,4 -26,0 Q-4,-4 0,-26 Z" fill={hue} />
      <path d="M0,-13 Q2,-2 13,0 Q2,2 0,13 Q-2,2 -13,0 Q-2,-2 0,-13 Z" fill="#fff" />
      <circle cx={-20} cy={22} r={2.4} fill={hue} opacity={0.8} />
      <circle cx={-31} cy={33} r={1.8} fill={hue} opacity={0.55} />
      <circle cx={18} cy={18} r={2.2} fill={SILVER} />
    </g>
  );
  if (!moving) return body;
  return (
    <g>
      <animateMotion dur="13s" repeatCount="indefinite" path="M0,0 C36,-34 70,10 34,30 C0,50 -44,26 -52,-6 C-58,-34 -24,-28 0,0 Z" />
      {body}
    </g>
  );
}

/** A crowned, prickly flower. Its down drifts off when it has gone to seed. */
function Thistle({ hue, moving, glow }: FormProps) {
  const gone = glow < 0.3;
  const crown = Array.from({ length: 11 }, (_, index) => -50 + index * 10);
  return (
    <g>
      <path d="M0,0 Q5,-50 0,-104" fill="none" stroke={gone ? '#8f8a6c' : '#5f8f62'} strokeWidth={4.5} strokeLinecap="round" />
      <path d="M2,-34 L-28,-52 L-16,-40 L-36,-36 L-14,-30 Z M2,-64 L30,-84 L18,-70 L38,-66 L14,-58 Z" fill={gone ? '#8f8a6c' : '#5f8f62'} />
      <path d="M-17,-104 Q-21,-128 0,-132 Q21,-128 17,-104 Q0,-94 -17,-104 Z" fill={gone ? '#9a9478' : '#6a9a70'} />
      <path d="M-14,-112 L-22,-118 M-6,-108 L-8,-98 M8,-108 L12,-98 M14,-112 L23,-118 M-17,-122 L-26,-126 M17,-122 L26,-126" stroke={gone ? '#b8b294' : '#8dbb8e'} strokeWidth={1.6} strokeLinecap="round" />
      <g stroke={hue} strokeWidth={2.4} strokeLinecap="round">
        {crown.map((angle) => (
          <path key={angle} d="M0,-130 L0,-158" transform={`rotate(${angle} 0 -122)`} opacity={gone ? 0.6 : 1} />
        ))}
      </g>
      {gone ? (
        <g className={moving ? styles.drift : undefined} stroke="#f1ecff" strokeWidth={1.3} strokeLinecap="round" opacity={0.85}>
          <path d="M30,-170 l0,-12 m-6,2 l6,10 l6,-10 M30,-170 l0,7" />
          <path d="M58,-196 l0,-10 m-5,2 l5,8 l5,-8 M58,-196 l0,6" />
          <path d="M-22,-186 l0,-10 m-5,2 l5,8 l5,-8 M-22,-186 l0,6" />
        </g>
      ) : null}
      <Seam path="M2,-20 L10,-20 L10,-8" from={[2, -20]} to={[10, -8]} />
    </g>
  );
}

/** A lamp on a post: the one who keeps the record keeps a light on. */
function Lantern({ hue, glow }: FormProps) {
  return (
    <g>
      <path d="M0,0 L0,-118 Q0,-134 16,-134 L26,-134" fill="none" stroke="#8d97aa" strokeWidth={4} strokeLinecap="round" />
      <path d="M26,-134 L26,-124" stroke="#8d97aa" strokeWidth={2} />
      <path d="M14,-124 L38,-124 L34,-116 L18,-116 Z" fill="#8d97aa" />
      <rect x={16} y={-116} width={20} height={30} rx={3} fill={hue} opacity={0.35 + 0.65 * glow} />
      <rect x={16} y={-116} width={20} height={30} rx={3} fill="none" stroke="#8d97aa" strokeWidth={2} />
      <path d="M26,-116 L26,-86" stroke="#8d97aa" strokeWidth={1.2} />
      <ellipse cx={26} cy={-98} rx={3.5} ry={6} fill="#fff8e6" opacity={0.5 + 0.5 * glow} />
      <path d="M17,-86 L35,-86 L31,-80 L21,-80 Z" fill="#8d97aa" />
      <Seam path="M0,-40 L-8,-48 L-8,-62" from={[0, -40]} to={[-8, -62]} />
    </g>
  );
}

/** A glowing orb that floats just over water, bobbing, then lowers itself
 * halfway in and makes the water glow. Its (0, 0) is the water's surface
 * under it: whatever part of it is below that line is hidden, which is what
 * makes it look dipped rather than laid on top. */
function Orb({ hue, moving }: FormProps) {
  return (
    <g>
      <defs>
        <clipPath id="orb-above-water">
          <rect x={-120} y={-260} width={240} height={260} />
        </clipPath>
      </defs>
      {/* The water's glow: lit while the orb is in, fading after it lifts. */}
      <ellipse cx={0} cy={15} rx={42} ry={15} fill={hue} className={moving ? styles.waterGlow : undefined} opacity={moving ? undefined : 0.18} />
      <ellipse cx={0} cy={1} rx={38} ry={3} fill="#fffdf2" className={moving ? styles.waterGlow : undefined} opacity={moving ? undefined : 0.15} />
      <ellipse cx={0} cy={0} rx={9} ry={2.6} className={moving ? styles.touchRing : undefined} fill="none" stroke="#f3f8ff" strokeWidth={1.6} opacity={moving ? undefined : 0} />
      <g clipPath="url(#orb-above-water)">
        <g className={moving ? styles.dip : undefined}>
          <circle cy={-40} r={30} fill={hue} opacity={0.3} />
          <circle cy={-40} r={20} fill={hue} />
          <circle cy={-40} r={11} fill="#fffdf2" />
          <circle cx={-6} cy={-47} r={3.4} fill="#fff" opacity={0.9} />
          <circle cx={15} cy={-28} r={2.4} fill={SILVER} />
        </g>
      </g>
    </g>
  );
}

/** A plain light, for a fairy nobody has dressed yet. */
function Wisp({ hue, moving }: FormProps) {
  return (
    <g className={moving ? styles.bob : undefined}>
      <path d="M0,12 Q-10,34 4,54 Q-2,38 8,24" fill={hue} opacity={0.45} />
      <circle r={15} fill={hue} />
      <circle r={7} fill="#fff" />
      <circle cx={18} cy={14} r={2.4} fill={SILVER} />
    </g>
  );
}

const FORMS: Record<string, (props: FormProps) => ReactNode> = {
  stone: Stone,
  shoot: Shoot,
  seedling: Seedling,
  feather: Feather,
  flame: Flame,
  thread: Thread,
  sunflower: Sunflower,
  spark: Spark,
  thistle: Thistle,
  lantern: Lantern,
  orb: Orb,
  wisp: Wisp,
};

export function FairyForm({ form, ...props }: FormProps & { form: string }) {
  const Draw = FORMS[form] ?? Wisp;
  return <>{Draw(props)}</>;
}
