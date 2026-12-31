/**
 * earApi.ts — the phone ear's calls to the server (routes/ear_phone.py).
 * JSON through the shared client, except the sound itself, which goes as
 * raw bytes.
 */
import { api, ApiError } from '../../api/client';
import type { Heard, ModeInfo, Send } from './earLogic';

export interface EarSetup {
  modes: ModeInfo[];
  draft_timeout: number;
  hearing_ready: boolean;
}

export interface Pending {
  conv: string;
  offset: number;
  card: string | null;
  kind?: string;
  /** Spark's mailbox message, so the reply door finds the answer to this one */
  mail?: number;
}

export interface SendAnswer {
  ok: boolean;
  id: string | null;
  kind: string;
  reply: string;
  pending?: Pending;
  off_record?: boolean;
}

export function getSetup(): Promise<EarSetup> {
  return api.get('/api/ear/phone/setup');
}

/** Send a stretch of sound (16-bit, 16 kHz) and get back the words, read. */
export async function hearSound(sound: ArrayBuffer): Promise<Heard> {
  const response = await fetch('/api/ear/phone/hear', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: sound,
  });
  if (response.status === 401) {
    window.location.href = '/login';
    throw new ApiError(401, 'Unauthorized');
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, body.error || 'The hearing failed');
  return body as Heard;
}

/** `record: false` is off the record: the Keeper hears it and answers, and
 * nothing goes in the journal (routes/ear.py receive). */
export function sendEntry(send: Send, record: boolean): Promise<SendAnswer> {
  return api.post('/api/ear/phone/send', {
    text: send.text,
    kind: send.kind,
    closed_by: send.closedBy,
    heard_at: new Date().toISOString(),
    record,
  });
}

/** `leave` is the fairy saying she wants the journal back (routes/ear.py). */
export function pollReply(pending: Pending): Promise<{ done: boolean; reply?: string; leave?: boolean }> {
  return api.post('/api/ear/phone/reply', pending);
}

export function deleteEntry(card: string): Promise<{ ok: boolean }> {
  return api.post('/api/ear/phone/delete', { card });
}
