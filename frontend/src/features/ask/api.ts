/**
 * api.ts — how the Ask page talks to the server (routes/ask.py).
 *
 * Plain fetch calls for the chats, the messages, attached files and the
 * "about you" lines, plus `followReply`, which reads a reply's words as they
 * arrive. A reply is written by its own process on the server, so the
 * connection that reads it can drop at any time (a deploy, a phone going to
 * sleep) without losing anything: `followReply` counts the pieces it has, and
 * reconnects asking only for the ones after them.
 */

export interface AskChatSummary {
  id: string;
  title: string;
  updated_at: string;
  running: boolean;
}

export interface AskChat extends AskChatSummary {
  created_at: string;
  model: string | null;
  titled_by_hand: boolean;
}

export interface AskAttachment {
  id: string;
  name: string;
  kind: 'image' | 'pdf' | 'text';
  size: number;
}

export interface AskSource {
  url: string;
  title: string;
  site: string;
}

export interface AskMessage {
  id: number;
  role: 'user' | 'assistant';
  body: string;
  attachments: AskAttachment[];
  sources: AskSource[];
  status: 'pending' | 'done' | 'stopped' | 'error';
  error: string | null;
  created_at: string;
}

export interface AskChatPayload {
  chat: AskChat;
  messages: AskMessage[];
}

export interface AskProfile {
  name: string;
  about: string;
  model: string;
  models: string[];
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: init?.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json', ...init.headers } : init?.headers,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error((data as { error?: string }).error || `Request failed (${response.status})`);
  return data as T;
}

const json = (body: unknown) => JSON.stringify(body);

export const askApi = {
  listChats: (search: string) =>
    call<{ chats: AskChatSummary[] }>(`/api/ask/chats${search ? `?q=${encodeURIComponent(search)}` : ''}`).then((d) => d.chats),
  createChat: () => call<AskChatPayload>('/api/ask/chats', { method: 'POST' }),
  getChat: (id: string) => call<AskChatPayload>(`/api/ask/chats/${id}`),
  rename: (id: string, title: string) => call(`/api/ask/chats/${id}`, { method: 'PATCH', body: json({ title }) }),
  remove: (id: string) => call(`/api/ask/chats/${id}`, { method: 'DELETE' }),
  send: (id: string, text: string, attachments: AskAttachment[], model: string) =>
    call<AskChatPayload>(`/api/ask/chats/${id}/send`, { method: 'POST', body: json({ text, attachments, model }) }),
  retry: (id: string) => call<AskChatPayload>(`/api/ask/chats/${id}/retry`, { method: 'POST' }),
  edit: (id: string, text: string) => call<AskChatPayload>(`/api/ask/chats/${id}/edit`, { method: 'POST', body: json({ text }) }),
  stop: (id: string) => call(`/api/ask/chats/${id}/stop`, { method: 'POST' }),
  upload: (id: string, file: File) => {
    const form = new FormData();
    form.append('file', file, file.name);
    return call<AskAttachment>(`/api/ask/chats/${id}/uploads`, { method: 'POST', body: form });
  },
  fileUrl: (chatId: string, fileId: string) => `/api/ask/chats/${chatId}/uploads/${encodeURIComponent(fileId)}`,
  profile: () => call<AskProfile>('/api/ask/profile'),
  saveProfile: (changes: Partial<AskProfile>) => call<AskProfile>('/api/ask/profile', { method: 'POST', body: json(changes) }),
};

/** One piece of a reply being written: some words, what it's doing, or the end. */
export type ReplyPiece = { t: 'text'; d: string } | { t: 'status'; d: string } | { t: 'done'; status: string } | { t: 'end' };

/**
 * Follow a reply as it's written, until it's finished. Calls `onPiece` for
 * each piece in order and `onEnd` once, when the reply is saved. Returns a
 * function that stops following (the reply itself carries on).
 *
 * This is a reconnecting reader: if the connection drops before the end, it
 * waits a moment and asks again from where it got to (`?from=`).
 */
export function followReply(chatId: string, onPiece: (piece: ReplyPiece) => void, onEnd: () => void): () => void {
  let received = 0;
  let cancelled = false;
  let controller: AbortController | null = null;

  const connect = async (): Promise<void> => {
    while (!cancelled) {
      controller = new AbortController();
      let ended = false;
      try {
        const response = await fetch(`/api/ask/chats/${chatId}/stream?from=${received}`, {
          credentials: 'same-origin',
          signal: controller.signal,
        });
        if (!response.ok || !response.body) throw new Error('stream failed');
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          // Frames are separated by a blank line; keep any half frame for later.
          const frames = buffer.split('\n\n');
          buffer = frames.pop() ?? '';
          for (const frame of frames) {
            const data = frame.split('\n').find((line) => line.startsWith('data: '));
            if (!data) continue;
            const piece = JSON.parse(data.slice(6)) as ReplyPiece | { t: 'reconnect' };
            if (piece.t === 'reconnect') continue;
            if (piece.t === 'end') {
              ended = true;
              continue;
            }
            received += 1;
            if (!cancelled) onPiece(piece);
          }
        }
      } catch {
        // a dropped connection — fall through and reconnect
      }
      if (cancelled) return;
      if (ended) {
        onEnd();
        return;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 600));
    }
  };
  void connect();
  return () => {
    cancelled = true;
    controller?.abort();
  };
}
