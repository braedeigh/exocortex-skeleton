/**
 * fairyLife.ts — the arithmetic behind the fairies drawing. No drawing here.
 *
 * Every rule that turns a fact into something you see lives in this file, so
 * the legend on the page and the picture can't drift apart:
 *
 *   how long since a fairy was called  ->  how brightly it glows
 *   how many times, ever               ->  how big it has grown
 *   the hour, and today's sunrise      ->  where the sun sits, how dark the sky is
 *   which of the last 28 days          ->  which bead on the rim
 *   which drawing a fairy has          ->  where in the scene it lives
 *   the date and the hour              ->  whether the grazer is passing through
 *
 * Used by ClearingGlass.tsx, FairyForm.tsx and FairiesPage.tsx.
 * Tests: fairyLife.test.ts.
 */
import type { Fairy } from './api';

/** The scene is drawn on a 1000 x 1000 board; the glass is a circle in it. */
export const BOARD = 1000;
export const GLASS = { x: 500, y: 500, radius: 430 };

export type WakeState = 'here' | 'awake' | 'drowsy' | 'dozing' | 'asleep' | 'unmet' | 'retired';

export interface Wake {
  state: WakeState;
  /** 0..1 — how strongly the fairy glows. */
  glow: number;
  /** The state in plain words, for the card. */
  words: string;
}

/**
 * Turn "hours since last called" into a state and a brightness.
 *
 * Five steps, not a smooth curve, so each can be named honestly on the card:
 * here now (the last twenty minutes), awake (today), drowsy (this week),
 * dozing (this month), asleep (longer). A retired fairy stays dim whatever
 * its history; one never called is "not met yet".
 */
export function wakeOf(hoursAgo: number | null, retired: boolean): Wake {
  if (retired) return { state: 'retired', glow: 0.2, words: 'retired, resting' };
  if (hoursAgo === null) return { state: 'unmet', glow: 0.16, words: 'not called yet' };
  if (hoursAgo < 1 / 3) return { state: 'here', glow: 1, words: 'here now' };
  if (hoursAgo < 24) return { state: 'awake', glow: 0.85, words: 'awake' };
  if (hoursAgo < 24 * 7) return { state: 'drowsy', glow: 0.55, words: 'drowsy' };
  if (hoursAgo < 24 * 30) return { state: 'dozing', glow: 0.34, words: 'dozing' };
  return { state: 'asleep', glow: 0.18, words: 'asleep' };
}

/**
 * How big a fairy is drawn, from how many times it has been called.
 *
 * A log scale: the first ten calls grow it as much as the next ninety, so a
 * much-used fairy is bigger without crowding out a new one. Runs 0.85 to 1.3.
 */
export function growth(visits: number): number {
  const full = Math.log10(1 + 300);
  return 0.85 + 0.45 * Math.min(1, Math.log10(1 + Math.max(0, visits)) / full);
}

/** "20 minutes ago", "7 hours ago", "3 days ago", "9 weeks ago". */
export function ago(hours: number | null): string {
  if (hours === null) return 'never';
  const plural = (count: number, unit: string) => `${count} ${unit}${count === 1 ? '' : 's'} ago`;
  if (hours < 1 / 60) return 'just now';
  if (hours < 1) return plural(Math.max(1, Math.round(hours * 60)), 'minute');
  if (hours < 48) return plural(Math.round(hours), 'hour');
  const days = hours / 24;
  if (days < 21) return plural(Math.round(days), 'day');
  if (days < 365) return plural(Math.round(days / 7), 'week');
  return plural(Math.round(days / 365), 'year');
}

/** The top of the soil at a given x: a gentle mound, highest in the middle. */
export function groundY(x: number): number {
  const fromCentre = (x - GLASS.x) / GLASS.radius;
  return 612 - 30 * (1 - fromCentre * fromCentre);
}

export interface Sky {
  /** 0 = full night, 1 = full day. */
  day: number;
  /** 0..1, peaking at sunrise and sunset. */
  twilight: number;
  /** Where the sun is (by day) or the moon (by night). */
  light: { x: number; y: number; isSun: boolean };
}

/**
 * Where the sun or moon sits and how light the sky is, from the clock.
 *
 * The sun rides one arc from the left horizon at sunrise, over the top at
 * midday, to the right horizon at sunset: its place on the arc is the real
 * fraction of today's daylight that has passed. The moon rides the same arc
 * through the night. (It is a clock, not an ephemeris: the moon here does
 * not know its real phase or rising time.) Daylight fades in and out over
 * about forty minutes either side of sunrise and sunset.
 */
export function skyAt(hour: number, sunrise: number, sunset: number): Sky {
  const fade = 0.7;
  const ramp = (value: number) => Math.min(1, Math.max(0, value));
  const smooth = (value: number) => value * value * (3 - 2 * value);
  const day = smooth(ramp((hour - sunrise + fade) / (2 * fade))) * smooth(ramp((sunset + fade - hour) / (2 * fade)));
  const twilight = 1 - Math.abs(day * 2 - 1);
  const isSun = hour >= sunrise && hour <= sunset;
  let progress: number;
  if (isSun) {
    progress = (hour - sunrise) / (sunset - sunrise);
  } else {
    const nightLength = 24 - (sunset - sunrise);
    const sinceSunset = hour > sunset ? hour - sunset : hour + 24 - sunset;
    progress = sinceSunset / nightLength;
  }
  const horizon = groundY(140);
  return {
    day,
    twilight,
    light: {
      x: GLASS.x - 365 * Math.cos(Math.PI * progress),
      y: horizon - 420 * Math.sin(Math.PI * progress),
      isSun,
    },
  };
}

export interface Bead {
  x: number;
  y: number;
  /** Which of the 28 days this bead is (0 = oldest), or null for a divider. */
  day: number | null;
}

/**
 * The ring of beads on the rim: 28 days in four sevens, with a larger bead
 * between each seven. 32 places, clockwise from the top. The oldest day sits
 * just right of the top bead and today sits just left of it, so the ring
 * closes on today.
 */
export function ringBeads(radius = GLASS.radius + 34): Bead[] {
  const beads: Bead[] = [];
  let day = 0;
  for (let place = 0; place < 32; place++) {
    const angle = (place / 32) * 2 * Math.PI;
    beads.push({
      x: GLASS.x + radius * Math.sin(angle),
      y: GLASS.y - radius * Math.cos(angle),
      day: place % 8 === 0 ? null : day++,
    });
  }
  return beads;
}

export interface Place {
  x: number;
  y: number;
  /** Rooted fairies stand on the soil; the rest hover, or lie under it. */
  rooted: boolean;
  /** Where its name goes, measured from (x, y). */
  labelDy: number;
}

/** Where each drawing lives. Rooted ones take their y from the soil line. */
const HOMES: Record<string, { x: number; y?: number; labelDy: number }> = {
  thistle: { x: 158, labelDy: 34 },
  lantern: { x: 342, labelDy: 34 },
  // The orb floats over the pond; its place is the water it touches.
  orb: { x: 241, y: groundY(241) + 6, labelDy: 62 },
  shoot: { x: 414, labelDy: 74 },
  seedling: { x: 598, labelDy: 74 },
  sunflower: { x: 822, labelDy: 34 },
  stone: { x: 392, y: 792, labelDy: 62 },
  feather: { x: 262, y: 352, labelDy: 78 },
  flame: { x: 428, y: 392, labelDy: 64 },
  thread: { x: 590, y: 408, labelDy: 64 },
  spark: { x: 672, y: 262, labelDy: 56 },
};

/** Open air for anyone without a home: an undressed fairy, or a second
 * fairy with the same drawing as another. */
const SPARE: ReadonlyArray<{ x: number; y: number }> = [
  { x: 742, y: 452 },
  { x: 342, y: 222 },
  { x: 540, y: 232 },
  { x: 232, y: 486 },
  { x: 706, y: 352 },
  { x: 452, y: 262 },
  { x: 618, y: 512 },
];

/**
 * Give every fairy a place in the scene.
 *
 * The first fairy with a given drawing gets that drawing's home. Anyone else
 * — no dressing, or a home already taken — takes the next spare patch of
 * air, in order, so a newly written fairy appears without anyone placing it.
 * Past the last spare patch they share the patches round-robin.
 */
export function placeFairies(fairies: ReadonlyArray<Pick<Fairy, 'key' | 'form'>>): Record<string, Place> {
  const taken = new Set<string>();
  const places: Record<string, Place> = {};
  let spare = 0;
  for (const fairy of fairies) {
    const home = HOMES[fairy.form];
    if (home && !taken.has(fairy.form)) {
      taken.add(fairy.form);
      const rooted = home.y === undefined;
      places[fairy.key] = { x: home.x, y: home.y ?? groundY(home.x), rooted, labelDy: home.labelDy };
    } else {
      const patch = SPARE[spare++ % SPARE.length];
      places[fairy.key] = { x: patch.x, y: patch.y, rooted: false, labelDy: 56 };
    }
  }
  return places;
}

export interface Signature {
  /** Seconds for one cycle of its glow. */
  seconds: number;
  /** Which of three rhythms it flashes in. */
  pattern: 0 | 1 | 2;
  /** Seconds to wait before the first cycle, so no two start together. */
  delay: number;
}

/**
 * A flash rhythm of its own for each fairy, the way each firefly species has
 * its own. Worked out from the fairy's name alone, so it never changes from
 * one visit to the next: the same fairy always blinks the same way.
 */
export function signature(key: string): Signature {
  let hash = 7;
  for (const letter of key) hash = (hash * 31 + letter.charCodeAt(0)) % 100003;
  return {
    seconds: 3.4 + (hash % 37) / 10,
    pattern: (hash % 3) as 0 | 1 | 2,
    delay: (hash % 23) / 10,
  };
}

/** Where the light of each form sits, measured from its (0, 0): the flower's
 * head, the lamp, the tip of the shoot. The glow is drawn there. */
export const LIGHT_AT: Record<string, { x: number; y: number }> = {
  sunflower: { x: 0, y: -236 },
  lantern: { x: 26, y: -100 },
  orb: { x: 0, y: -70 },
  thistle: { x: 0, y: -128 },
  shoot: { x: 20, y: -40 },
  seedling: { x: 0, y: -44 },
  flame: { x: 0, y: -14 },
};

/** The default colour for a fairy whose dressing names none. */
export const PLAIN_HUE = '#d9d2ff';

/** How long the grazer takes to cross, and how long its patch takes to recover. */
export const GRAZER_CROSSING_MINUTES = 4;
export const GRAZER_PATCH_MINUTES = 90;
/** Where it may stop to graze: open grass, clear of the pond and the fairies' homes. */
const GRAZING_SPOTS = [470, 548, 655, 705, 765, 880];

export interface Grazer {
  /** Set while it is walking across: how far along, 0 (left edge) to 1, and
   * how many seconds into the walk. */
  crossing: { progress: number; seconds: number } | null;
  /** Set after it has gone: where it grazed, and how far the patch has
   * recovered, 0 (just trampled) to 1 (grown back). */
  patch: { x: number; age: number } | null;
  /** Which visit this is, so the drawing can tell one from the next. */
  visit: string;
}

/**
 * Whether the grazer is passing through, from the clock alone.
 *
 * A rare visitor on a fixed timetable nobody set: about one hour in three
 * has a visit, at a minute worked out from the date and the hour, so every
 * device shows the same visit and a reload lands in the middle of it rather
 * than starting it over. If a new visit starts while an old patch is still
 * recovering, the new one is the one shown. It walks across in four minutes; for the hour and a
 * half after, the patch it grazed is first flat, then grows back taller and
 * greener than the grass around it, then settles.
 */
export function grazerAt(now: Date): Grazer | null {
  for (let back = 0; back <= 2; back++) {
    const hourStart = new Date(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours() - back);
    const stamp = hourStart.getFullYear() * 1000000 + (hourStart.getMonth() + 1) * 10000 + hourStart.getDate() * 100 + hourStart.getHours();
    const hash = Math.imul(stamp, 2654435761) >>> 0;
    if ((hash >>> 8) % 3 !== 0) continue;
    const start = hourStart.getTime() + ((hash >>> 12) % 52) * 60000;
    const minutes = (now.getTime() - start) / 60000;
    if (minutes < 0) continue;
    const visit = String(stamp);
    if (minutes < GRAZER_CROSSING_MINUTES) {
      return { crossing: { progress: minutes / GRAZER_CROSSING_MINUTES, seconds: minutes * 60 }, patch: null, visit };
    }
    const sinceLeft = minutes - GRAZER_CROSSING_MINUTES;
    if (sinceLeft < GRAZER_PATCH_MINUTES) {
      const x = GRAZING_SPOTS[(hash >>> 20) % GRAZING_SPOTS.length];
      return { crossing: null, patch: { x, age: sinceLeft / GRAZER_PATCH_MINUTES }, visit };
    }
  }
  return null;
}

/**
 * How tall the grass stands in a grazed patch, against ordinary grass (1).
 * Flat at first (0.3), then past its old height to half as tall again at
 * the two-thirds mark, then back down to ordinary as the patch closes.
 */
export function regrowth(age: number): number {
  if (age < 0.12) return 0.3;
  if (age < 0.66) return 0.3 + (1.5 - 0.3) * ((age - 0.12) / 0.54);
  return 1.5 - 0.5 * ((age - 0.66) / 0.34);
}
