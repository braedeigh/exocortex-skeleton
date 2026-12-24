import { createFileRoute } from '@tanstack/react-router';
import { WikiIndexPage } from '../features/wiki/WikiIndexPage';
import { useDeactivateFrames } from '../shell/useIframeView';

// The Wiki — one index of every thread and person in the journal, reached
// from the More menu.
export const Route = createFileRoute('/wiki')({
  component: WikiRoute,
});

function WikiRoute() {
  useDeactivateFrames();
  return <WikiIndexPage />;
}
