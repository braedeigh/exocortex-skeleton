import { useEffect, useMemo, useState } from 'react';
import { Link } from '@tanstack/react-router';
import {
  cellValue,
  everyMonth,
  gridMax,
  monthLabel,
  monthLong,
  shadePercent,
  type Measure,
  type ProjectDetail,
  type ProjectsOverview,
  type Together,
} from './projectsMath';
import styles from './TerrainProjectsView.module.css';
import { TerrainRoomHeader } from './TerrainRoomHeader';

/**
 * TerrainProjectsView — "what was built when", one of the terrain's rooms.
 *
 * The app's code is cut into projects (projects.json). This room shows the
 * work that went into each one over time, and lets you open one project to
 * see what belongs to it.
 *
 * Reads three doors (routes/project_history.py; the numbers are worked out in
 * projecthistory.py):
 *   GET /api/observatory/terrain/projects           every project, month by month
 *   GET /api/observatory/terrain/projects/<id>      one project close up
 *   GET /api/observatory/terrain/projects/together  the files that change with a file
 *
 * Four decisions about the drawing:
 *
 * 1. **A grid of months, not a line chart.** Twelve projects along one time
 *    axis would be twelve tangled lines. A grid gives each project its own
 *    row and each month its own column, so "when was the kitchen built" is
 *    read straight across.
 * 2. **One hue, light to dark, and the number printed in the cell.** Shade
 *    carries how much; the number says exactly how much. Colour never has to
 *    be trusted alone, and the grid is a real table for a screen reader.
 * 3. **Commits or sessions, one at a time.** They are different measures on
 *    different scales, so a switch picks one. Two scales in one cell would
 *    make the shade mean nothing.
 * 4. **Tap a file to see its companions.** The files that change in the same
 *    commits, each with its own project: a file whose companions sit in
 *    another project is where two projects are tangled.
 *
 * Prompt that produced it: "I am interested in seeing which parts of the
 * exocortex are built over time and which files are associated with which
 * files and broadly what the title of the project they're acting in is."
 */

const MEASURES: readonly { key: Measure; label: string }[] = [
  { key: 'commits', label: 'Commits' },
  { key: 'sessions', label: 'Sessions' },
];

function getJson<T>(url: string): Promise<T> {
  return fetch(url, { credentials: 'include' }).then((r) =>
    r.ok ? (r.json() as Promise<T>) : Promise.reject(new Error(String(r.status))),
  );
}

/** A project's name as a small chip; "shared" for a file no project owns. */
function ProjectChip({ id }: { id: string | null }) {
  return <span className={id ? styles.chip : styles.chipNone}>{id ?? 'shared'}</span>;
}

export function TerrainProjectsView() {
  const [overview, setOverview] = useState<ProjectsOverview | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [measure, setMeasure] = useState<Measure>('commits');
  const [picked, setPicked] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [filePath, setFilePath] = useState<string | null>(null);
  const [together, setTogether] = useState<Together | null>(null);

  // Load every project's month-by-month counts once, on arrival.
  useEffect(() => {
    let alive = true;
    getJson<ProjectsOverview>('/api/observatory/terrain/projects')
      .then((data) => {
        if (!alive) return;
        setOverview(data);
        setState('ready');
        // Open on the project with the most commits, so the lower half is
        // never empty on arrival.
        const busiest = [...data.projects].sort((a, b) => b.commits - a.commits)[0];
        setPicked((current) => current ?? busiest?.id ?? null);
      })
      .catch(() => {
        if (alive) setState('error');
      });
    return () => {
      alive = false;
    };
  }, []);

  // Load the picked project's close-up. The old one stays on screen until the
  // new one lands; the file's companions belong to the old project, so they go.
  useEffect(() => {
    if (!picked) return undefined;
    let alive = true;
    setFilePath(null);
    setTogether(null);
    getJson<ProjectDetail>(`/api/observatory/terrain/projects/${encodeURIComponent(picked)}`)
      .then((data) => {
        if (alive) setDetail(data);
      })
      .catch(() => {
        if (alive) setDetail(null);
      });
    return () => {
      alive = false;
    };
  }, [picked]);

  // Load the files that change together with the tapped file.
  useEffect(() => {
    if (!filePath) return undefined;
    let alive = true;
    getJson<Together>(`/api/observatory/terrain/projects/together?path=${encodeURIComponent(filePath)}`)
      .then((data) => {
        if (alive) setTogether(data);
      })
      .catch(() => {
        if (alive) setTogether(null);
      });
    return () => {
      alive = false;
    };
  }, [filePath]);

  const months = useMemo(() => everyMonth(overview?.months ?? []), [overview]);
  const max = useMemo(
    () => (overview ? gridMax(overview, months, measure) : 0),
    [overview, months, measure],
  );
  const totals = overview?.projects.find((p) => p.id === picked) ?? null;

  return (
    <section className={styles.view} aria-label="What was built when, by project">
      <TerrainRoomHeader
        title="Projects"
        sub="What was built when, and which files change together."
      >
        <div className={styles.measures} role="group" aria-label="What the grid counts">
          {MEASURES.map((m) => (
            <button
              key={m.key}
              type="button"
              className={[styles.measure, measure === m.key ? styles.measureOn : ''].filter(Boolean).join(' ')}
              aria-pressed={measure === m.key}
              onClick={() => setMeasure(m.key)}
            >
              {m.label}
            </button>
          ))}
        </div>
      </TerrainRoomHeader>

      {state === 'loading' ? <p className={styles.note}>Reading the history…</p> : null}
      {state === 'error' ? <p className={styles.note}>Couldn&rsquo;t read the project history.</p> : null}

      {overview && months.length > 0 ? (
        <>
          <div className={styles.gridWrap}>
            <table className={styles.grid}>
              <caption className={styles.caption}>
                {measure === 'commits'
                  ? 'Commits that changed each project’s files, by month. Darker means more.'
                  : 'Sessions that worked in each project, by month. Darker means more.'}
              </caption>
              <thead>
                <tr>
                  <th scope="col" className={styles.corner}>
                    Project
                  </th>
                  {months.map((month, index) => (
                    <th key={month} scope="col" className={styles.month}>
                      {monthLabel(month, index === 0)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {overview.projects.map((project) => (
                  <tr key={project.id} className={project.id === picked ? styles.rowOn : undefined}>
                    <th scope="row" className={styles.name}>
                      <button
                        type="button"
                        className={styles.nameButton}
                        aria-pressed={project.id === picked}
                        onClick={() => setPicked(project.id)}
                      >
                        {project.name}
                      </button>
                    </th>
                    {months.map((month) => {
                      const value = cellValue(overview, project.id, month, measure);
                      const cell = overview.timeline[project.id]?.[month];
                      return (
                        <td
                          key={month}
                          className={styles.cell}
                          style={{
                            background: `color-mix(in srgb, var(--accent) ${shadePercent(value, max)}%, transparent)`,
                          }}
                          title={`${project.name} · ${monthLong(month)} · ${cell?.commits ?? 0} commits, ${cell?.sessions ?? 0} sessions`}
                        >
                          {value > 0 ? value : <span className={styles.zero}>·</span>}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {totals ? (
            <div className={styles.detail}>
              <h3 className={styles.detailTitle}>{totals.name}</h3>
              <p className={styles.what}>{totals.what}</p>
              <p className={styles.stats}>
                {totals.commits} commits
                {totals.first ? <> · first {totals.first} · latest {totals.latest}</> : null} ·{' '}
                {totals.sessions} sessions · {totals.live_items} live build items
              </p>

              {detail && detail.id === totals.id ? (
                <div className={styles.columns}>
                  <section className={styles.column} aria-label="Files changed most">
                    <h4 className={styles.columnTitle}>Files changed most</h4>
                    {detail.files.length === 0 ? <p className={styles.note}>No commits yet.</p> : null}
                    <ul className={styles.list}>
                      {detail.files.map((file) => (
                        <li key={file.path}>
                          <button
                            type="button"
                            className={[styles.fileButton, filePath === file.path ? styles.fileOn : '']
                              .filter(Boolean)
                              .join(' ')}
                            aria-expanded={filePath === file.path}
                            onClick={() => setFilePath(filePath === file.path ? null : file.path)}
                          >
                            <span className={styles.path}>{file.path}</span>
                            <span className={styles.count}>{file.commits}</span>
                          </button>
                          {filePath === file.path && together && together.path === file.path ? (
                            <ul className={styles.companions} aria-label={`Files that change with ${file.path}`}>
                              {together.with.length === 0 ? (
                                <li className={styles.note}>It has only ever changed alone.</li>
                              ) : null}
                              {together.with.map((other) => (
                                <li key={other.path} className={styles.companion}>
                                  <ProjectChip id={other.project} />
                                  <span className={styles.path}>{other.path}</span>
                                  <span className={styles.count}>
                                    {other.shared} of {together.commits}
                                  </span>
                                </li>
                              ))}
                            </ul>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                    <p className={styles.hint}>Tap a file to see the files that change in the same commits.</p>
                  </section>

                  <section className={styles.column} aria-label="Latest sessions">
                    <h4 className={styles.columnTitle}>
                      Latest sessions{detail.session_count > detail.sessions.length ? ` (of ${detail.session_count})` : ''}
                    </h4>
                    {detail.sessions.length === 0 ? <p className={styles.note}>No session is filed here yet.</p> : null}
                    <ul className={styles.list}>
                      {detail.sessions.map((session) => (
                        <li key={session.id}>
                          <Link to="/observatory/$botId" params={{ botId: session.id }} className={styles.sessionLink}>
                            <span className={styles.sessionTitle}>{session.title || session.id}</span>
                            <span className={styles.sessionMeta}>
                              {session.last_at.slice(0, 10)}
                              {session.also.map((other) => (
                                <ProjectChip key={other} id={other} />
                              ))}
                            </span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </section>

                  <section className={styles.column} aria-label="Live build items">
                    <h4 className={styles.columnTitle}>Planned, not yet built</h4>
                    {detail.items.length === 0 ? <p className={styles.note}>Nothing in the build log.</p> : null}
                    <ul className={styles.list}>
                      {detail.items.map((item) => (
                        <li key={item.id} className={styles.item}>
                          <span className={styles.itemTitle}>{item.title}</span>
                          <span className={styles.sessionMeta}>
                            #{item.id} · {item.status}
                            {item.raised_on ? ` · ${item.raised_on}` : ''}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </section>
                </div>
              ) : (
                <p className={styles.note}>Reading {totals.name}…</p>
              )}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
