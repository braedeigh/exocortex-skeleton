/**
 * NotebookCards — the notebooks, one card each, at the top of the Personal
 * room on the Observatory (SessionLane.tsx mounts them there).
 *
 * A notebook isn't a session: it never closes, goes idle, or folds into Done,
 * so it stands above the room's sessions rather than among them. A card shows
 * the notebook's name and when its last note was saved; tapping it opens the
 * notebook page (NotebookPage.tsx). The list comes from GET /api/notebooks
 * (./api.ts useNotebooks) — nothing here names a notebook.
 *
 * Prompt: "I'm imagining in my 'personal' sessions area".
 */
import { useNavigate } from '@tanstack/react-router';
import { entryClock, entryDate, useNotebooks } from './api';
import styles from './NotebookCard.module.css';

/** "today at 11:02 PM", "yesterday at …", or "on Nov 15, 2026". */
function lastSaved(ts: string): string {
  const now = new Date();
  const local = (d: Date) =>
    `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const day = ts.slice(0, 10);
  if (day === local(now)) return `today at ${entryClock(ts)}`;
  if (day === local(yesterday)) return `yesterday at ${entryClock(ts)}`;
  return `on ${entryDate(ts)}`;
}

export function NotebookCards() {
  const navigate = useNavigate();
  const { data } = useNotebooks();
  const notebooks = data?.notebooks ?? [];
  if (notebooks.length === 0) return null;
  return (
    <div className={styles.list}>
      {notebooks.map((notebook) => (
        <button
          key={notebook.slug}
          type="button"
          className={styles.card}
          onClick={() => void navigate({ to: '/observatory/notebook/$slug', params: { slug: notebook.slug } })}
          data-track="notebook-open"
        >
          <span className={styles.icon} aria-hidden="true">
            📓
          </span>
          <span className={styles.text}>
            <span className={styles.name}>{notebook.name}</span>
            <span className={styles.when}>
              {notebook.last_said_at ? `Last note saved ${lastSaved(notebook.last_said_at)}` : 'No notes yet'}
            </span>
          </span>
          <span className={styles.chevron} aria-hidden="true">
            ›
          </span>
        </button>
      ))}
    </div>
  );
}
