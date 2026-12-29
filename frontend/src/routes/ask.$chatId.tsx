import { createFileRoute } from '@tanstack/react-router';

/**
 * /ask/<chat id> — one Ask chat. The page itself is drawn by the parent
 * route (ask.tsx), which reads the id from here; this route only makes the
 * address real.
 */
export const Route = createFileRoute('/ask/$chatId')({
  component: () => null,
});
