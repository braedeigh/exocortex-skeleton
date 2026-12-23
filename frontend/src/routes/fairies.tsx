import { createFileRoute } from '@tanstack/react-router';
import { FairiesPage } from '../features/fairies/FairiesPage';
import { useDeactivateFrames } from '../shell/useIframeView';

// The fairy cast, drawn: a glass to look into, each persona glowing by how
// recently it was called. Born native; reads GET /api/fairies.
export const Route = createFileRoute('/fairies')({
  component: FairiesRoute,
});

function FairiesRoute() {
  useDeactivateFrames();
  return <FairiesPage />;
}
