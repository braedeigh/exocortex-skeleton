import { createFileRoute } from '@tanstack/react-router';
import { WikiThreadPage } from '../features/wiki/WikiThreadPage';
import { useDeactivateFrames } from '../shell/useIframeView';

// One thread as a wiki page — where a link in the wiki's front-page article
// lands. The `wiki_.` filename un-nests it from /wiki (wiki.tsx renders no
// <Outlet/>), the same trick as threads_.$slug.tsx.
export const Route = createFileRoute('/wiki_/$slug')({
  component: WikiThreadRoute,
});

function WikiThreadRoute() {
  useDeactivateFrames();
  const { slug } = Route.useParams();
  // Remount on slug change so nothing carries over between threads.
  return <WikiThreadPage key={slug} slug={slug} />;
}
