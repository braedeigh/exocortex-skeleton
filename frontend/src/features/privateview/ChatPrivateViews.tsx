/**
 * ChatPrivateViews — the "to look at" cards inside the chat that asked for them.
 *
 * What this is, in plain English: when she asks a session (the Keeper, or any
 * other) to pull up a document, the files it found show up right there in
 * that conversation, under the agent's latest words, the same orange card
 * as elsewhere. The view remembers which session asked
 * (scripts/show_private.py reads EXOCORTEX_CONV_ID), so this picks out
 * that session's views. While they're on screen the bottom popup leaves them
 * out (claimInChat), so a card never shows twice.
 *
 * Mounted in ObservatoryPage beside ChatApprovalCard.
 *
 * Prompt: "Can you make it pop up in a keeper section?" — "Inside the chat
 * that asked."
 */
import { useEffect } from 'react';
import { PrivateViewCard } from './PrivateViewCard';
import { claimInChat, usePrivateViews } from './privateViewApi';
import styles from '../sudo/Sudo.module.css';

export function ChatPrivateViews({ convId }: { convId: string }) {
  const { data } = usePrivateViews();
  const mine = (data?.open ?? []).filter((view) => view.conv === convId);
  const ids = mine.map((view) => view.id).join(',');
  useEffect(() => (ids ? claimInChat(ids.split(',')) : undefined), [ids]);
  if (!mine.length) return null;
  return (
    <div className={styles.inline}>
      {mine.map((view) => (
        <PrivateViewCard key={view.id} view={view} />
      ))}
    </div>
  );
}
