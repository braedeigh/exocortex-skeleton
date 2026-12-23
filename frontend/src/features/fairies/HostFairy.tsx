/**
 * HostFairy.tsx — the one fairy who holds the whole glass: the app itself,
 * given a body. She is the first thing the fairies page shows, and tapping
 * her is the way into the meadow.
 *
 * She is half grown and half made, down a seam: one wing veined like a leaf,
 * the other traced like a circuit; one arm pale, the other metal. She sits
 * with the glass in her lap, and the meadow in it is the real one, live and
 * small (ClearingGlass.tsx with its names turned off).
 *
 * What she is reading:
 *
 *   her eyes     open while any agent has used a tool in the last fifteen
 *                minutes; closed, resting, otherwise
 *   her wings    brighter the more tool calls the agents have made today
 *   her heart    beats on the same pace as the machine's in the meadow
 *   her crown    one light per fairy in the cast, in its colour, as bright
 *                as that fairy is awake
 *
 * Touches: ClearingGlass.tsx (the meadow in her lap), fairyLife.ts (the same
 * awake rule the meadow uses), HostFairy.module.css.
 *
 * Prompt: "one embodied exocortex fairy that sits above them, and acts as the
 * controller fairy ... if I click it I can go into the meadow"
 */
import type { ReactNode } from 'react';
import type { FairyCast } from './api';
import { PLAIN_HUE, wakeOf } from './fairyLife';
import styles from './HostFairy.module.css';

/** Agents count as "working now" when the last tool call was this recent. */
export const AWAKE_WITHIN_MINUTES = 15;

interface Props {
  cast: FairyCast;
  /** The meadow, already built, to sit in her lap. */
  glass: ReactNode;
  onEnter: () => void;
  still: boolean;
}

/** In plain words, how she is and why. */
export function hostMood(ground: FairyCast['ground']): { awake: boolean; words: string } {
  const idle = ground.idle_minutes;
  if (idle !== null && idle < AWAKE_WITHIN_MINUTES) {
    return { awake: true, words: `awake — agents are working (${ground.calls_today.toLocaleString()} tool calls today)` };
  }
  if (idle === null) return { awake: false, words: 'resting — no agent has worked here yet' };
  const hours = idle / 60;
  const since = hours < 1 ? `${Math.round(idle)} minutes` : hours < 48 ? `${Math.round(hours)} hours` : `${Math.round(hours / 24)} days`;
  return { awake: false, words: `resting — the last agent worked ${since} ago` };
}

const ORB = { x: 500, y: 890, radius: 300 };
const HEAD = { x: 500, y: 300 };

export function HostFairy({ cast, glass, onEnter, still }: Props) {
  const mood = hostMood(cast.ground);
  const busy = Math.min(1, cast.ground.calls_today / 1000);
  const beatSeconds = 10 - 7 * busy;
  const wingGlow = 0.35 + 0.55 * busy;
  // The crown: the cast's lights in an arc over her head.
  const crown = cast.fairies.map((fairy, index) => {
    const share = cast.fairies.length > 1 ? index / (cast.fairies.length - 1) : 0.5;
    const angle = Math.PI * (1.12 - 1.24 * share);
    return {
      key: fairy.key,
      x: HEAD.x + 190 * Math.cos(angle),
      y: HEAD.y - 170 * Math.sin(angle),
      hue: fairy.hue || PLAIN_HUE,
      glow: wakeOf(fairy.hours_ago, fairy.retired).glow,
    };
  });
  const wing = 'M0,0 C-90,-190 -300,-330 -400,-250 C-470,-190 -400,-60 -250,0 C-420,20 -440,190 -330,220 C-230,246 -90,130 0,40 Z';

  return (
    <div className={`${styles.host} ${still ? styles.still : ''}`}>
      <svg viewBox="0 0 1000 1240" className={styles.figure} aria-hidden="true">
        <defs>
          <linearGradient id="host-robe" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#3b2f7a" />
            <stop offset="1" stopColor="#151033" />
          </linearGradient>
          <linearGradient id="host-leaf-wing" x1="1" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#8fe6a0" />
            <stop offset="1" stopColor="#2f8f7a" />
          </linearGradient>
          <linearGradient id="host-made-wing" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#9fdcff" />
            <stop offset="1" stopColor="#5b5fd0" />
          </linearGradient>
          <radialGradient id="host-aura">
            <stop offset="0" stopColor="#b9a2ff" stopOpacity="0.5" />
            <stop offset="1" stopColor="#b9a2ff" stopOpacity="0" />
          </radialGradient>
        </defs>

        <circle cx={500} cy={420} r={460} fill="url(#host-aura)" className={styles.aura} style={{ animationDuration: `${beatSeconds}s` }} />

        {/* The wings: grown on her left, made on her right. */}
        <g transform="translate(470,430)" opacity={wingGlow}>
         <g className={styles.wing}>
          <path d={wing} fill="url(#host-leaf-wing)" />
          <path d="M0,0 C-120,-120 -260,-230 -380,-230 M-60,-70 C-150,-90 -250,-70 -330,-30 M-130,-150 C-200,-200 -280,-250 -340,-270 M-10,30 C-140,60 -260,130 -330,200 M-120,70 C-200,80 -300,70 -390,40" className={styles.vein} />
         </g>
        </g>
        <g transform="translate(530,430) scale(-1,1)" opacity={wingGlow}>
         <g className={`${styles.wing} ${styles.wingLate}`}>
          <path d={wing} fill="url(#host-made-wing)" />
          <path d="M0,0 L-90,-90 L-200,-90 L-270,-160 L-360,-160 M-90,-90 L-90,-190 L-170,-260 M-200,-90 L-290,-30 L-380,-30 M-10,30 L-110,80 L-230,80 L-300,150 M-110,80 L-110,160 L-200,200" className={styles.trace} />
          {[[-90, -90], [-200, -90], [-270, -160], [-170, -260], [-290, -30], [-110, 80], [-230, 80], [-300, 150], [-200, 200], [-360, -160]].map(([x, y], index) => (
            <circle key={index} cx={x} cy={y} r={6} className={styles.node} style={{ animationDelay: `${index * 0.6}s` }} />
          ))}
         </g>
        </g>

        {/* Her robe, pooled round the glass in her lap. */}
        <path d="M400,470 Q160,760 220,1150 Q500,1270 780,1150 Q840,760 600,470 Z" fill="url(#host-robe)" />
        <path d="M426,410 Q500,384 574,410 L612,660 L388,660 Z" fill="url(#host-robe)" />

        {/* Her heart: a chip, beating at the machine's pace. */}
        <path d="M500,476 L526,491 L526,521 L500,536 L474,521 L474,491 Z" className={styles.chip} />
        <circle cx={500} cy={506} r={30} className={styles.heartHalo} style={{ animationDuration: `${beatSeconds}s` }} />
        <circle cx={500} cy={506} r={6} className={styles.heart} style={{ animationDuration: `${beatSeconds}s` }} />

        {/* Neck and head: pale on the grown side, metal on the made side. */}
        <path d="M478,350 L478,410 Q500,424 522,410 L522,350 Z" fill="#d9d2f2" />
        <circle cx={HEAD.x} cy={HEAD.y} r={66} fill="#ece7ff" />
        <path d={`M${HEAD.x},${HEAD.y - 66} A66,66 0 0 1 ${HEAD.x},${HEAD.y + 66} Z`} fill="#b9c4dc" />
        <path d={`M${HEAD.x},${HEAD.y - 66} L${HEAD.x},${HEAD.y + 66}`} stroke="#8d97b8" strokeWidth={2} />
        <circle cx={HEAD.x + 46} cy={HEAD.y + 8} r={4} fill="#7fe6ff" />
        <path d={`M${HEAD.x + 46},${HEAD.y + 8} L${HEAD.x + 30},${HEAD.y + 30} L${HEAD.x + 12},${HEAD.y + 30}`} fill="none" stroke="#7fe6ff" strokeWidth={2} opacity={0.8} />

        {/* Her eyes: open while agents are working, closed while she rests. */}
        {mood.awake ? (
          <g>
            <ellipse cx={HEAD.x - 24} cy={HEAD.y - 4} rx={7} ry={9} fill="#2a2350" />
            <ellipse cx={HEAD.x + 24} cy={HEAD.y - 4} rx={7} ry={9} fill="#123a52" />
            <circle cx={HEAD.x - 22} cy={HEAD.y - 7} r={2.4} fill="#fff" />
            <circle cx={HEAD.x + 26} cy={HEAD.y - 7} r={2.4} fill="#bff2ff" />
          </g>
        ) : (
          <path d={`M${HEAD.x - 34},${HEAD.y - 4} q10,9 20,0 M${HEAD.x + 14},${HEAD.y - 4} q10,9 20,0`} fill="none" stroke="#2a2350" strokeWidth={3.4} strokeLinecap="round" />
        )}
        <path d={`M${HEAD.x - 12},${HEAD.y + 28} q12,9 24,0`} fill="none" stroke="#5a4f8a" strokeWidth={3} strokeLinecap="round" />

        {/* Her hair is grass; her crown is a mast, like the machine's. */}
        <g className={styles.hair}>
          <path d="M440,270 Q400,180 356,150 M452,250 Q440,160 420,110 M474,238 Q476,150 462,96 M526,238 Q530,150 548,100 M548,250 Q566,170 592,120 M560,270 Q604,190 646,160" />
          <path d="M438,290 Q392,330 384,420 M562,290 Q608,330 616,420" />
        </g>
        <path d="M500,234 L500,150" stroke="#b7c2d8" strokeWidth={4} strokeLinecap="round" />
        <circle cx={500} cy={146} r={6} fill="#e8fbff" />
        <path d="M480,134 Q500,114 520,134 M468,122 Q500,90 532,122" className={styles.signal} style={{ animationDuration: `${beatSeconds}s` }} />

        {/* Her crown: one light per fairy, as bright as that fairy is awake. */}
        {crown.map((light) => (
          <g key={light.key}>
            <circle cx={light.x} cy={light.y} r={26} fill={light.hue} opacity={0.22 * light.glow} />
            <circle cx={light.x} cy={light.y} r={8} fill={light.hue} opacity={0.3 + 0.7 * light.glow} />
          </g>
        ))}

        {/* Her arms come down round the glass: grown on one side, made on the other. */}
        <path d={`M432,430 Q250,560 ${ORB.x - 292},${ORB.y - 40}`} fill="none" stroke="#e3dcfa" strokeWidth={30} strokeLinecap="round" />
        <path d={`M568,430 Q750,560 ${ORB.x + 292},${ORB.y - 40}`} fill="none" stroke="#aab6d0" strokeWidth={30} strokeLinecap="round" />
        <path d={`M610,470 L700,560 M700,560 L742,640`} fill="none" stroke="#7fe6ff" strokeWidth={2} opacity={0.7} />
        <circle cx={700} cy={560} r={5} fill="#7fe6ff" />
      </svg>

      {/* The meadow in her lap: the real one, small. */}
      <div className={styles.lap}>{glass}</div>

      {/* Her hands, over the glass's edge. */}
      <svg viewBox="0 0 1000 1240" className={styles.hands} aria-hidden="true">
        <ellipse cx={ORB.x - 286} cy={ORB.y - 20} rx={30} ry={46} fill="#ece7ff" transform={`rotate(-14 ${ORB.x - 286} ${ORB.y - 20})`} />
        <ellipse cx={ORB.x + 286} cy={ORB.y - 20} rx={30} ry={46} fill="#b9c4dc" transform={`rotate(14 ${ORB.x + 286} ${ORB.y - 20})`} />
      </svg>

      {/* One tap target over all of her: the way into the meadow. */}
      <button type="button" className={styles.enter} onClick={onEnter} aria-label={`${cast.host.name}, ${mood.words}. Go into the meadow.`} />
    </div>
  );
}
