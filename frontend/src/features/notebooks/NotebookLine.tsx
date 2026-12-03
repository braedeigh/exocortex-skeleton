/**
 * NotebookLine — the strip at the top of a chat whose notebook switch is on:
 * "📓 saving to <notebook>", tapping through to the notebook page.
 *
 * In a notebook chat every message she sends on the record is saved to the
 * notebook word for word, before the reply (docs/notebooks.md). This line is
 * how she can always see that her words are being kept, and where. Mounted
 * by observatory/ObservatoryPage.tsx when the conversation's `notebook` is set;
 * the name comes from ./api.ts useNotebooks.
 */
import { useNavigate } from '@tanstack/react-router';
import { useNotebooks } from './api';
import styles from './NotebookLine.module.css';

export function NotebookLine({ slug }: { slug: string }) {
  const navigate = useNavigate();
  const { data } = useNotebooks();
  const name = data?.notebooks.find((notebook) => notebook.slug === slug)?.name ?? slug;
  return (
    <button
      type="button"
      className={styles.line}
      onClick={() => void navigate({ to: '/observatory/notebook/$slug', params: { slug } })}
      title={`Every message you send here on the record is saved to ${name}. Open it.`}
    >
      <span aria-hidden="true">📓</span> saving to {name}
    </button>
  );
}
