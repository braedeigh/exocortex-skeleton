/**
 * PrivateViewHost — the bottom-of-page popup for private views. Mounted once
 * at the app root (routes/__root.tsx, beside SudoHost and FileRequestHost),
 * so the files she asked for reach her on whatever page she's on.
 *
 * It behaves like the sudo popup: the oldest open view as an orange card, an
 * × that tucks it into a small pill, and a newer first view opening it again.
 * It stays hidden while the Observatory roster is showing the cards itself
 * or the chat that asked is showing it (ChatPrivateViews), and while a sudo
 * request is up. It goes before a file-to-edit request
 * (FileRequestHost waits for it): she has just asked to see these, and they
 * delete themselves in minutes.
 */
import { useState, useSyncExternalStore } from 'react';
import { inlineShown, subscribeInline } from '../sudo/inlineClaim';
import { useSudoRequests } from '../sudo/sudoApi';
import { PrivateViewCard } from './PrivateViewCard';
import { subscribeInChat, usePrivateViews, viewsInChat } from './privateViewApi';
import styles from '../sudo/Sudo.module.css';

export function PrivateViewHost() {
  const { data } = usePrivateViews();
  const sudo = useSudoRequests();
  const inline = useSyncExternalStore(subscribeInline, inlineShown);
  // Which view she tucked away — a newer first view pops it back open.
  const [tuckedId, setTuckedId] = useState<string | null>(null);
  const inChat = useSyncExternalStore(subscribeInChat, viewsInChat);
  const open = (data?.open ?? []).filter((view) => !inChat.has(view.id));
  if (!open.length || inline || (sudo.data?.open.length ?? 0) > 0) return null;
  const first = open[0];

  if (tuckedId === first.id) {
    return (
      <button type="button" className={styles.pill} onClick={() => setTuckedId(null)}>
        <span className={styles.pillBadge}>{open.length}</span>
        {open.length === 1 ? 'thing' : 'things'} to look at
      </button>
    );
  }

  return (
    <div className={styles.popup} role="dialog" aria-label="files to look at">
      <button type="button" className={styles.close} aria-label="Tuck away" onClick={() => setTuckedId(first.id)}>
        ×
      </button>
      <PrivateViewCard key={first.id} view={first} />
      {open.length > 1 ? <p className={styles.more}>+{open.length - 1} more after this one</p> : null}
    </div>
  );
}
