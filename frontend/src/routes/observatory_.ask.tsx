import { createFileRoute, redirect } from '@tanstack/react-router';
import styles from '../features/observatory/AskSplit.module.css';
import { ObservatoryPage } from '../features/observatory/ObservatoryPage';
import { askSearch } from '../features/observatory/askSearch';
import { TerrainPage } from '../features/terrain/TerrainPage';
import { useDeactivateFrames } from '../shell/useIframeView';

/**
 * /observatory/ask?conv=<id> — one session that is waiting on her, in a
 * window of its own: its terrain on the left (the map opened on that agent,
 * picked out even if it's idle) and its chat on the right, where she answers.
 * The ear opens it when she clicks a notice (notices.py builds the address).
 * On a narrow screen only the chat shows.
 *
 * A static path beside /observatory/$botId, like /observatory/helpers: the
 * router ranks a fixed segment above the placeholder, so "ask" never reaches
 * the chat route as a bot id.
 *
 * Prompt that produced it: "i can click it at which point it opens an agent
 * session for me in a new window. i want that agent session to be on the
 * right side, and the terrain of that highlighted agent on the left".
 */
export const Route = createFileRoute('/observatory_/ask')({
  validateSearch: askSearch,
  beforeLoad: () => {
    if (typeof window === 'undefined') return;
    if (window.VIEW_MODE === 'public') throw redirect({ to: '/' });
  },
  component: AskRoute,
});

function AskRoute() {
  useDeactivateFrames();
  const { conv } = Route.useSearch();
  if (!conv) return <div style={{ padding: 24 }}>No session named in the address.</div>;
  return (
    <div className={styles.row}>
      <div className={styles.terrain}>
        <TerrainPage key={conv} agent={conv} build={null} />
      </div>
      <div className={styles.chat}>
        <ObservatoryPage key={conv} botId="session" convId={conv} />
      </div>
    </div>
  );
}
