import { createFileRoute, redirect } from '@tanstack/react-router';
import { NotebookPage } from '../features/notebooks/NotebookPage';
import { useDeactivateFrames } from '../shell/useIframeView';

/**
 * /observatory/notebook/<slug> — one notebook's page: every entry, kept word
 * for word, and a box to add one (features/notebooks/NotebookPage.tsx; the
 * design in docs/notebooks.md). Reached from the notebook's card at the top
 * of the Personal room and from the line at the top of a notebook chat — not
 * from the nav. Un-nested like /observatory/brief/<id>.
 * Auth-only — a notebook is her own words.
 */
export const Route = createFileRoute('/observatory_/notebook/$slug')({
  beforeLoad: () => {
    if (typeof window === 'undefined') return;
    if (window.VIEW_MODE === 'public') throw redirect({ to: '/' });
  },
  component: NotebookRoute,
});

function NotebookRoute() {
  useDeactivateFrames();
  const { slug } = Route.useParams();
  return <NotebookPage key={slug} slug={slug} />;
}
