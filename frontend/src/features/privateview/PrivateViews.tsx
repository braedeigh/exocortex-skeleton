/**
 * PrivateViews — the open private views as orange cards, for the top of the
 * Observatory roster, beside the sudo and file-to-edit cards. Renders nothing
 * when there are none.
 *
 * While it's on screen it tells the bottom popups to stay down
 * (features/sudo/inlineClaim.ts, the same claim the sudo cards make), so a
 * view never shows in two places at once.
 */
import { useEffect } from 'react';
import { claimInline } from '../sudo/inlineClaim';
import { PrivateViewCard } from './PrivateViewCard';
import { usePrivateViews } from './privateViewApi';
import styles from '../sudo/Sudo.module.css';

export function PrivateViews() {
  const { data } = usePrivateViews();
  useEffect(() => claimInline(), []);
  const open = data?.open ?? [];
  if (!open.length) return null;
  return (
    <div className={styles.inline}>
      {open.map((view) => (
        <PrivateViewCard key={view.id} view={view} />
      ))}
    </div>
  );
}
