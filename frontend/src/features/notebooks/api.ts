/**
 * api.ts — typed calls for notebooks (routes/notebooks.py; the design in
 * docs/notebooks.md).
 *
 * A notebook keeps the owner's notes about one thing word for word, like the
 * journal, but in its own section: nothing here is a journal card. The
 * Personal room shows a card per notebook (NotebookCard.tsx, from
 * `useNotebooks`), the notebook page lists its entries (NotebookPage.tsx), and
 * a chat with the notebook switch on says so at its top (NotebookLine.tsx).
 */
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';

export interface NotebookSummary {
  slug: string;
  name: string;
  /** When the newest entry was said, 'YYYY-MM-DD HH:MM:SS', or null. */
  last_said_at: string | null;
  entries: number;
  /** Her newest open Personal chat saving to this notebook, if any. */
  conversation: string | null;
}

export interface NotebookEntry {
  id: string;
  /** B her words · K a session's words she kept · S context. */
  who: 'B' | 'K' | 'S';
  ts: string;
  body: string;
  label: string | null;
  door: string | null;
  session: string | null;
  reply_to: string | null;
  /** What an answer answers, or null when that entry is gone. */
  reply_context: { id: string; ts: string; who: string; snippet: string } | null;
  edited: string | null;
  /** Inside its 24 hours from being saved — can still be changed or deleted. */
  editable: boolean;
  locks_at: string | null;
}

export interface NotebookPageData {
  notebook: { slug: string; name: string; file: string; conversation: string | null };
  entries: NotebookEntry[];
}

const base = (slug: string) => `/api/notebooks/${encodeURIComponent(slug)}`;

/** Every notebook. Shared by every room that asks, refreshed each minute. */
export function useNotebooks(enabled = true) {
  return useQuery({
    queryKey: ['notebooks'],
    queryFn: ({ signal }) => api.get<{ notebooks: NotebookSummary[] }>('/api/notebooks', signal),
    enabled,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
}

export function getNotebook(slug: string, signal?: AbortSignal): Promise<NotebookPageData> {
  return api.get(base(slug), signal);
}

/** The quick typing box: saved now, no reply. `held` means the database was
 * busy and it lands within the minute. */
export function addEntry(slug: string, body: string): Promise<NotebookEntry | { id: string; held: true }> {
  return api.post(`${base(slug)}/add`, { body });
}

export function addNote(slug: string, on: string, body: string): Promise<NotebookEntry | { id: string; held: true }> {
  return api.post(`${base(slug)}/note`, { on, body });
}

export function updateEntry(slug: string, id: string, body: string): Promise<NotebookEntry> {
  return api.post(`${base(slug)}/update`, { id, body });
}

export function deleteEntry(slug: string, id: string): Promise<{ ok: true }> {
  return api.post(`${base(slug)}/delete`, { id });
}

/** The chat to talk it through in — her open one, or a new one in Personal. */
export function talkItThrough(slug: string): Promise<{ conversation: string; created: boolean }> {
  return api.post(`${base(slug)}/talk`, {});
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "Nov 15, 2026" from a 'YYYY-MM-DD…' stamp. */
export function entryDate(ts: string): string {
  const month = MONTHS[parseInt(ts.slice(5, 7), 10) - 1] ?? '';
  return `${month} ${parseInt(ts.slice(8, 10), 10)}, ${ts.slice(0, 4)}`;
}

/** "11:02 PM" from a 'YYYY-MM-DD HH:MM…' stamp. */
export function entryClock(ts: string): string {
  const hour = parseInt(ts.slice(11, 13), 10);
  if (Number.isNaN(hour)) return '';
  return `${hour % 12 || 12}:${ts.slice(14, 16)} ${hour >= 12 ? 'PM' : 'AM'}`;
}
