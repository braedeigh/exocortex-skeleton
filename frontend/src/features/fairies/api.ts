/**
 * api.ts — the fairies page's one call (routes/fairies.py, GET /api/fairies).
 *
 * What comes back is the whole picture: each persona found among the command
 * files, how the owner wants it drawn, and its history of being called. The
 * server works all of it out (fairycast.py); nothing is computed here.
 */
import { api } from '../../api/client';

export interface Fairy {
  /** The command's file name, e.g. the `x` in /x. */
  key: string;
  name: string;
  /** What it is for — the command file's own description line. */
  role: string;
  /** Which drawing it gets (see FairyForm.tsx). Undressed personas are 'wisp'. */
  form: string;
  /** Its colour as #rrggbb, or '' for the default. */
  hue: string;
  /** A line of its own, quoted from its file by whoever dressed it. */
  line: string;
  retired: boolean;
  /** How many words its file is, and when the file was last rewritten. */
  words: number;
  recut_at: string;
  /** Times called, ever. */
  visits: number;
  first_at: string | null;
  last_at: string | null;
  /** Hours since the last call, by the server's clock. Null = never called. */
  hours_ago: number | null;
  last_conv: { id: string; title: string } | null;
  /** Calls per day for the last 28 days, oldest first, ending today. */
  days: number[];
}

export interface FairyCast {
  title: string;
  now: string;
  /** Calls per day across the cast, same 28 days. */
  ring: number[];
  /** Small counts about the ground: today's journal cards and tool calls,
   * minutes since the last tool call, night-crew crickets switched on,
   * things set down in the shed. */
  ground: {
    cards_today: number;
    calls_today: number;
    /** Minutes since any agent last used a tool. Null = never. */
    idle_minutes: number | null;
    crickets_on: number;
    shed_count: number;
  };
  /** The one fairy who holds the whole glass: the app itself, embodied. */
  host: { name: string };
  fairies: Fairy[];
}

export function getFairyCast(signal?: AbortSignal): Promise<FairyCast> {
  return api.get('/api/fairies', signal);
}
