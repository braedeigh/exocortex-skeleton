import { describe, expect, it } from 'vitest';
import { cellValue, everyMonth, gridMax, monthLabel, shadePercent, type ProjectsOverview } from './projectsMath';

const overview: ProjectsOverview = {
  projects: [
    { id: 'journal', name: 'Journal', what: '', commits: 3, sessions: 1, live_items: 0, first: null, latest: null },
    { id: 'kitchen', name: 'Kitchen', what: '', commits: 9, sessions: 4, live_items: 0, first: null, latest: null },
  ],
  months: ['2026-11', '2027-02'],
  timeline: {
    journal: { '2026-11': { commits: 3, sessions: 1 } },
    kitchen: { '2027-02': { commits: 9, sessions: 4 } },
  },
};

describe('the Projects grid', () => {
  it('gives a quiet month its own column, across a year end', () => {
    expect(everyMonth(overview.months)).toEqual(['2026-11', '2026-12', '2027-01', '2027-02']);
    expect(everyMonth([])).toEqual([]);
  });

  it('reads a month with no work as zero and scales to the biggest cell of the chosen measure', () => {
    const months = everyMonth(overview.months);
    expect(cellValue(overview, 'journal', '2026-12', 'commits')).toBe(0);
    expect(gridMax(overview, months, 'commits')).toBe(9);
    expect(gridMax(overview, months, 'sessions')).toBe(4);
  });

  it('shades nothing for zero, tints the smallest count, and stops short of solid', () => {
    expect(shadePercent(0, 9)).toBe(0);
    expect(shadePercent(1, 100)).toBeGreaterThanOrEqual(10);
    expect(shadePercent(9, 9)).toBe(55);
    expect(shadePercent(3, 9)).toBeLessThan(shadePercent(6, 9));
  });

  it('names the year on the first column and on each January', () => {
    expect(monthLabel('2026-11', true)).toBe('Nov ’26');
    expect(monthLabel('2026-12', false)).toBe('Dec');
    expect(monthLabel('2027-01', false)).toBe('Jan ’27');
  });
});
