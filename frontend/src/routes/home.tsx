import { createFileRoute } from '@tanstack/react-router';
import { HomePage } from '../features/home/HomePage';
import { useDeactivateFrames } from '../shell/useIframeView';

// The home's lights (features/home): one card per bulb plus "Both".
export const Route = createFileRoute('/home')({
  component: HomeRoute,
});

function HomeRoute() {
  useDeactivateFrames();
  return <HomePage />;
}
