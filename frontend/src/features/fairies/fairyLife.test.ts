import { describe, expect, it } from 'vitest';
import { GLASS, GRAZER_CROSSING_MINUTES, GRAZER_PATCH_MINUTES, ago, grazerAt, groundY, growth, placeFairies, regrowth, ringBeads, signature, skyAt, wakeOf } from './fairyLife';

/** The drawing is only honest if these rules hold, because the page's legend
 * states them in words. */

describe('how recently called becomes how awake', () => {
  it('dims step by step as the last call recedes, and never brightens with age', () => {
    const ages = [0.1, 5, 30, 24 * 6, 24 * 20, 24 * 90];
    const glows = ages.map((hours) => wakeOf(hours, false).glow);
    expect(glows).toEqual([...glows].sort((a, b) => b - a));
    expect(ages.map((hours) => wakeOf(hours, false).state)).toEqual([
      'here', 'awake', 'drowsy', 'drowsy', 'dozing', 'asleep',
    ]);
  });

  it('keeps a retired fairy at rest even if it was called a minute ago', () => {
    expect(wakeOf(0.01, true).state).toBe('retired');
    expect(wakeOf(null, false).state).toBe('unmet');
  });

  it('says how long ago in the unit a person would use', () => {
    expect([0.33, 7, 72, 24 * 63].map(ago)).toEqual([
      '20 minutes ago', '7 hours ago', '3 days ago', '9 weeks ago',
    ]);
  });
});

describe('how often called becomes size', () => {
  it('grows with use, fast at first, and stops at a ceiling', () => {
    expect(growth(0)).toBeCloseTo(0.85);
    expect(growth(10) - growth(0)).toBeGreaterThan(growth(100) - growth(10) - 0.02);
    expect(growth(100)).toBeGreaterThan(growth(10));
    expect(growth(5000)).toBeCloseTo(1.3);
  });
});

describe('the sky keeps the real day', () => {
  const sunrise = 7.4;
  const sunset = 17.6;

  it('puts the sun at the horizon at both ends of the day and overhead at midday', () => {
    const dawn = skyAt(sunrise, sunrise, sunset).light;
    const noon = skyAt((sunrise + sunset) / 2, sunrise, sunset).light;
    const dusk = skyAt(sunset, sunrise, sunset).light;
    expect(dawn.x).toBeLessThan(noon.x);
    expect(noon.x).toBeLessThan(dusk.x);
    expect(noon.x).toBeCloseTo(GLASS.x);
    expect(noon.y).toBeLessThan(dawn.y - 300);
    expect(dawn.y).toBeCloseTo(dusk.y);
    expect(noon.isSun).toBe(true);
  });

  it('is dark at midnight, light at midday, and in between at sunrise', () => {
    expect(skyAt(0.5, sunrise, sunset).day).toBe(0);
    expect(skyAt(12.5, sunrise, sunset).day).toBe(1);
    const rising = skyAt(sunrise, sunrise, sunset);
    expect(rising.day).toBeGreaterThan(0.2);
    expect(rising.day).toBeLessThan(0.8);
    expect(rising.twilight).toBeGreaterThan(0.5);
    expect(skyAt(1, sunrise, sunset).light.isSun).toBe(false);
  });
});

describe('the ring of beads', () => {
  it('holds 28 days in four sevens and closes on today beside the top bead', () => {
    const beads = ringBeads();
    expect(beads).toHaveLength(32);
    expect(beads.filter((bead) => bead.day === null)).toHaveLength(4);
    expect(beads.map((bead) => bead.day).filter((day) => day !== null)).toEqual(
      Array.from({ length: 28 }, (_, index) => index),
    );
    expect(beads[0].day).toBeNull();
    expect(beads[31].day).toBe(27);
    expect(beads[31].x).toBeLessThan(beads[0].x);
  });
});

describe('where everyone lives', () => {
  it('gives each drawing its home once, and open air to newcomers and doubles', () => {
    const places = placeFairies([
      { key: 'a', form: 'sunflower' },
      { key: 'b', form: 'sunflower' },
      { key: 'c', form: 'wisp' },
      { key: 'd', form: 'stone' },
    ]);
    expect(places.a.rooted).toBe(true);
    expect(places.a.y).toBeCloseTo(groundY(places.a.x));
    expect(places.b.rooted).toBe(false);
    expect(places.d.y).toBeGreaterThan(groundY(places.d.x));
    const spots = Object.values(places).map((place) => `${place.x},${place.y}`);
    expect(new Set(spots).size).toBe(4);
  });

  it('keeps everyone inside the glass, however many arrive', () => {
    const crowd = Array.from({ length: 20 }, (_, index) => ({ key: `n${index}`, form: 'wisp' }));
    for (const place of Object.values(placeFairies(crowd))) {
      expect(Math.hypot(place.x - GLASS.x, place.y - GLASS.y)).toBeLessThan(GLASS.radius - 60);
    }
  });

  it('gives a fairy the same flash rhythm every time', () => {
    expect(signature('ember')).toEqual(signature('ember'));
    expect(signature('ember').seconds).toBeGreaterThanOrEqual(3.4);
  });
});

describe('the grazer keeps a timetable', () => {
  // Walk one whole week a minute at a time, the way the page's clock does.
  const minutes = Array.from({ length: 7 * 24 * 60 }, (_, index) => new Date(2026, 5, 1, 0, index));
  const seen = minutes.map((minute) => grazerAt(minute));

  it('is a rare visitor: across the meadow only a small part of the week', () => {
    const crossing = seen.filter((grazer) => grazer?.crossing).length;
    expect(crossing).toBeGreaterThan(60);
    expect(crossing).toBeLessThan(minutes.length * 0.05);
  });

  it('walks one way without jumping, then leaves a patch that ages and closes', () => {
    const first = seen.findIndex((grazer) => grazer?.crossing);
    const walk = seen.slice(first, first + GRAZER_CROSSING_MINUTES).map((grazer) => grazer?.crossing?.progress);
    expect(walk).toEqual([0, 0.25, 0.5, 0.75]);
    const after = seen.slice(first + GRAZER_CROSSING_MINUTES, first + GRAZER_CROSSING_MINUTES + 30);
    const ages = after.map((grazer) => grazer?.patch?.age ?? -1);
    expect(ages[0]).toBe(0);
    expect(ages).toEqual([...ages].sort((a, b) => a - b));
    expect(new Set(after.map((grazer) => grazer?.patch?.x)).size).toBe(1);
    // A patch never outlasts its time: by then it has closed, or a newer visit has taken over.
    const later = seen[first + GRAZER_CROSSING_MINUTES + GRAZER_PATCH_MINUTES];
    expect(later === null || later.visit !== seen[first]?.visit).toBe(true);
  });

  it('shows the same visit to everyone asking at the same moment', () => {
    expect(grazerAt(new Date(2026, 5, 3, 14, 20))).toEqual(grazerAt(new Date(2026, 5, 3, 14, 20)));
  });

  it('leaves grass flat, then taller than before, then ordinary again', () => {
    expect(regrowth(0)).toBeCloseTo(0.3);
    expect(regrowth(0.66)).toBeCloseTo(1.5);
    expect(regrowth(1)).toBeCloseTo(1);
  });
});
