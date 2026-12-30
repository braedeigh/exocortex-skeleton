/**
 * HomePage — the home's lights, one card each, plus a "Both" card that
 * drives every light at once (it is "All" with more than two). The page
 * reads /api/home/lights (routes/home.py) and each card sends its own
 * changes; see LightCard.tsx.
 *
 * The Both card starts from the first light that answers, and offers
 * colour only if some light can make it, over the warmth every light
 * shares.
 *
 * Prompt that produced this (technical part): "Dupe the lifx adjuster
 * thingy as well for a page in the exocortex."
 */
import { useQuery } from '@tanstack/react-query';
import { getLights } from './homeApi';
import type { LightCapabilities } from './homeApi';
import { LightCard } from './LightCard';
import styles from './HomePage.module.css';

export function HomePage() {
  const lights = useQuery({ queryKey: ['home-lights'], queryFn: ({ signal }) => getLights(signal) });
  const list = lights.data?.lights ?? [];
  const answering = list.filter((light) => light.reachable && light.state);

  // The Both card's abilities: colour if any light has it, and only the
  // warmth every light can reach.
  const shared: LightCapabilities | null = answering.length
    ? {
        colour: answering.some((light) => light.capabilities.colour),
        kelvin_min: Math.max(...answering.map((light) => light.capabilities.kelvin_min)),
        kelvin_max: Math.min(...answering.map((light) => light.capabilities.kelvin_max)),
        product: null,
      }
    : null;
  const refresh = () => void lights.refetch();

  return (
    <div className={styles.page}>
      <h1 className={styles.title}>Lights</h1>
      <p className={styles.subtitle}>Changes go to the bulbs as you move a control.</p>
      {lights.isLoading && <p className={styles.loading}>Looking for the lights…</p>}
      {lights.isError && <p className={styles.error}>Couldn't reach the lights: {(lights.error as Error).message}</p>}
      {lights.data && !list.length && <p className={styles.loading}>No lights found on the network.</p>}
      <div className={styles.grid}>
        {list.length > 1 && shared && (
          <LightCard
            target="all"
            title={list.length === 2 ? 'Both' : 'All'}
            capabilities={shared}
            state={answering[0].state}
            reachable
            onSettled={refresh}
          />
        )}
        {list.map((light) => (
          <LightCard
            key={light.id}
            target={light.id}
            title={light.label}
            capabilities={light.capabilities}
            state={light.state}
            reachable={light.reachable}
            error={light.error}
            onSettled={refresh}
          />
        ))}
      </div>
    </div>
  );
}
