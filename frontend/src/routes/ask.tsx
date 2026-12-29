import { createFileRoute, redirect } from '@tanstack/react-router';
import { AskPage } from '../features/ask/AskPage';
import { useDeactivateFrames } from '../shell/useIframeView';

/**
 * /ask — Ask, the plain claude.ai-style chat (features/ask). This route draws
 * the whole page; its child, /ask/<chat id> (ask.$chatId.tsx), only puts the
 * chat's id in the address. One page under both, so going from a new chat
 * to its own address after the first question doesn't redraw it (the input
 * card's slide to the bottom would be lost). Not for public visitors: the
 * server doesn't serve them its API either.
 */
export const Route = createFileRoute('/ask')({
  beforeLoad: () => {
    if (typeof window !== 'undefined' && window.VIEW_MODE === 'public') throw redirect({ to: '/' });
  },
  component: AskRoute,
});

function AskRoute() {
  useDeactivateFrames();
  return <AskPage />;
}
