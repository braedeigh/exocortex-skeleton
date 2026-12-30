import { createFileRoute, redirect } from '@tanstack/react-router';
import { TerrainProjectsView } from '../features/terrain/TerrainProjectsView';
import { useDeactivateFrames } from '../shell/useIframeView';

/**
 * /terrain/projects — the Projects room of the terrain: what was built when,
 * project by project, and which files change together
 * (features/terrain/TerrainProjectsView), fed by the code-history and session
 * tables in exo.db.
 *
 * Un-nested (the `terrain_.` prefix) like its siblings: a full page of the
 * same rank, reached through the rooms index; "← Rooms" reopens the hallway.
 * Same auth guard — it names files, sessions and build-log items.
 */
export const Route = createFileRoute('/terrain_/projects')({
  beforeLoad: () => {
    if (typeof window === 'undefined') return;
    if (window.VIEW_MODE === 'public') throw redirect({ to: '/' });
  },
  component: ProjectsRoute,
});

function ProjectsRoute() {
  useDeactivateFrames();
  return <TerrainProjectsView />;
}
