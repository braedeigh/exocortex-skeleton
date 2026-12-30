import { createFileRoute } from '@tanstack/react-router';
import { EarPage } from '../features/ear/EarPage';
import { useDeactivateFrames } from '../shell/useIframeView';

// The ear on her phone: hold to talk, or always on (features/ear).
export const Route = createFileRoute('/ear')({
  component: EarRoute,
});

function EarRoute() {
  useDeactivateFrames();
  return <EarPage />;
}
