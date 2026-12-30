/**
 * PrivateViewCard — one private view as an orange card.
 *
 * What this is, in plain English: an agent found files she asked for and put
 * them on her screen without looking at them (scripts/show_private.py). The
 * card says what they are, how many, and how long until they're deleted.
 * "Look" opens the viewer (PrivateViewer.tsx), where she can save one to her
 * phone; "Done" deletes them now.
 *
 * Used in two places with the same card: the Observatory roster
 * (PrivateViews) and the bottom popup on every other page (PrivateViewHost).
 * It wears the sudo card's styles, so every "an agent is waiting on you"
 * looks alike.
 */
import { useState } from 'react';
import { Button } from '../../ui';
import { minutesLeft, useDismissPrivateView } from './privateViewApi';
import type { PrivateView } from './privateViewApi';
import { PrivateViewer } from './PrivateViewer';
import styles from '../sudo/Sudo.module.css';

export function PrivateViewCard({ view }: { view: PrivateView }) {
  const dismiss = useDismissPrivateView();
  const [looking, setLooking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const count = view.items.length;
  const left = minutesLeft(view);

  async function done() {
    setBusy(true);
    try {
      await dismiss(view.id);
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Couldn’t reach the server.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={styles.card}>
      <div className={styles.head}>
        <span className={styles.tag}>to look at</span>
        <span className={styles.label}>{view.label}</span>
      </div>
      <p className={styles.reason}>
        {count} {count === 1 ? 'file' : 'files'} · deleted in {left} min, or when you press Done
      </p>
      <div className={styles.row}>
        <Button type="button" data-track="private-view-open" onClick={() => setLooking(true)}>
          Look
        </Button>
        <Button type="button" variant="secondary" disabled={busy} data-track="private-view-done" onClick={() => void done()}>
          Done
        </Button>
      </div>
      {message ? <p className={styles.message}>{message}</p> : null}
      {looking ? <PrivateViewer view={view} onClose={() => setLooking(false)} onDone={done} /> : null}
    </div>
  );
}
