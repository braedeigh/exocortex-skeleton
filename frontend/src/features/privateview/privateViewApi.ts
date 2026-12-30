/**
 * privateViewApi.ts — the typed door to /api/private-view (routes/private_view.py).
 *
 * What this is, in plain English: an agent has put some files on her screen
 * for a few minutes (scripts/show_private.py) without ever seeing them. This
 * polls for those views so the orange card can appear, gives the addresses
 * of each preview and file, and closes a view (which deletes its files).
 *
 * Nothing here is cached: every answer is `no-store` on the server, and the
 * viewer holds the files only in memory while it is open.
 *
 * Touches: routes/private_view.py, PrivateViewCard.tsx, PrivateViewer.tsx,
 * PrivateViewHost.tsx, PrivateViews.tsx, ChatPrivateViews.tsx.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { api } from '../../api/client';

export interface PrivateItem {
  n: number;
  name: string;
  kind: 'image' | 'pdf' | 'other';
  mime: string;
  size: number;
  has_thumb: boolean;
}

export interface PrivateView {
  id: string;
  label: string;
  /** The session that asked, whose chat shows the card ('' if none). */
  conv: string;
  /** Seconds since 1970, like the server's clock. */
  created: number;
  expires: number;
  items: PrivateItem[];
}

export const PRIVATE_VIEWS_KEY = ['private-views'] as const;

/** Poll the open views every few seconds; paused while the tab is hidden. */
export function usePrivateViews() {
  return useQuery({
    queryKey: PRIVATE_VIEWS_KEY,
    queryFn: ({ signal }) => api.get<{ open: PrivateView[] }>('/api/private-view', signal),
    refetchInterval: 4000,
    refetchIntervalInBackground: false,
    staleTime: 0,
  });
}

/** Done: delete the view on the server, refreshing the list when it answers. */
export function useDismissPrivateView() {
  const client = useQueryClient();
  return useCallback(
    async (id: string) => {
      try {
        await api.post(`/api/private-view/${id}/dismiss`);
      } finally {
        void client.invalidateQueries({ queryKey: PRIVATE_VIEWS_KEY });
      }
    },
    [client],
  );
}

export function thumbUrl(view: PrivateView, item: PrivateItem): string {
  return `/api/private-view/${view.id}/${item.n}/thumb`;
}

export function fileUrl(view: PrivateView, item: PrivateItem): string {
  return `/api/private-view/${view.id}/${item.n}/file`;
}

/** "gone in 12 min" — how long until the server deletes the view. */
export function minutesLeft(view: PrivateView, nowMs = Date.now()): number {
  return Math.max(0, Math.ceil((view.expires * 1000 - nowMs) / 60000));
}

// Which views a chat is showing right now, so the bottom popup leaves them out.
// A tiny shared set with the subscribe/snapshot shape useSyncExternalStore
// wants, the same idea as sudo/inlineClaim.ts but per view.
let shownInChat: ReadonlySet<string> = new Set();
const chatListeners = new Set<() => void>();

/** Mark views as shown in a chat; returns the undo, for a useEffect cleanup. */
export function claimInChat(ids: string[]) {
  shownInChat = new Set([...shownInChat, ...ids]);
  chatListeners.forEach((listener) => listener());
  return () => {
    const next = new Set(shownInChat);
    ids.forEach((id) => next.delete(id));
    shownInChat = next;
    chatListeners.forEach((listener) => listener());
  };
}

export function subscribeInChat(listener: () => void) {
  chatListeners.add(listener);
  return () => chatListeners.delete(listener);
}

export function viewsInChat() {
  return shownInChat;
}
