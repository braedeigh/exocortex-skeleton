/**
 * projectsMath.ts — the small sums behind the Projects room
 * (TerrainProjectsView.tsx), kept apart so they can be tested without a page.
 *
 * It holds the shapes GET /api/observatory/terrain/projects returns
 * (routes/project_history.py, projecthistory.py), and three pure helpers:
 * which months the grid shows, how strongly a cell is shaded, and how a month
 * is named in a column heading.
 */

/** Which of the two counts the grid is showing. */
export type Measure = 'commits' | 'sessions';

export interface MonthCell {
  commits: number;
  sessions: number;
}

export interface ProjectTotals {
  id: string;
  name: string;
  what: string;
  commits: number;
  sessions: number;
  live_items: number;
  first: string | null;
  latest: string | null;
}

export interface ProjectsOverview {
  projects: ProjectTotals[];
  months: string[];
  timeline: Record<string, Record<string, MonthCell>>;
}

export interface ProjectDetail {
  id: string;
  name: string;
  what: string;
  files: { path: string; commits: number }[];
  sessions: { id: string; title: string; room: string; last_at: string; also: string[] }[];
  session_count: number;
  items: { id: number; status: string; title: string; raised_on: string | null }[];
}

export interface Together {
  path: string;
  project: string | null;
  commits: number;
  with: { path: string; project: string | null; shared: number }[];
}

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * Fill the gaps between the first and last month that had any work.
 * The server lists only months where something happened; a quiet month has to
 * be a column too, or two busy months a season apart would sit side by side.
 */
export function everyMonth(months: readonly string[]): string[] {
  if (months.length === 0) return [];
  const sorted = [...months].sort();
  const [firstYear, firstMonth] = sorted[0].split('-').map(Number);
  const [lastYear, lastMonth] = sorted[sorted.length - 1].split('-').map(Number);
  const out: string[] = [];
  for (let year = firstYear, month = firstMonth; year < lastYear || (year === lastYear && month <= lastMonth); ) {
    out.push(`${year}-${String(month).padStart(2, '0')}`);
    month += 1;
    if (month > 12) {
      month = 1;
      year += 1;
    }
  }
  return out;
}

/** One cell's count for the chosen measure; a month with no row is zero. */
export function cellValue(
  overview: ProjectsOverview,
  projectId: string,
  month: string,
  measure: Measure,
): number {
  return overview.timeline[projectId]?.[month]?.[measure] ?? 0;
}

/** The biggest count in the grid for the chosen measure — the top of the shade scale. */
export function gridMax(overview: ProjectsOverview, months: readonly string[], measure: Measure): number {
  let max = 0;
  for (const project of overview.projects) {
    for (const month of months) max = Math.max(max, cellValue(overview, project.id, month, measure));
  }
  return max;
}

/**
 * How strongly a cell is shaded, as a percentage of the accent colour.
 * One hue, light to dark: zero is unshaded, the smallest real count is still
 * clearly tinted (10%), and the biggest stops at 55% so the number printed on
 * the cell stays readable in both themes.
 */
export function shadePercent(value: number, max: number): number {
  if (value <= 0 || max <= 0) return 0;
  return Math.round(10 + 45 * (value / max));
}

/** "2026-12" as a column heading: the month, with the year on January and on the first column. */
export function monthLabel(month: string, isFirst: boolean): string {
  const [year, number] = month.split('-').map(Number);
  const name = MONTH_NAMES[number - 1] ?? month;
  return isFirst || number === 1 ? `${name} ’${String(year).slice(2)}` : name;
}

/** "2026-12" spelled out, for a cell's hover line. */
export function monthLong(month: string): string {
  const [year, number] = month.split('-').map(Number);
  return `${MONTH_NAMES[number - 1] ?? month} ${year}`;
}
