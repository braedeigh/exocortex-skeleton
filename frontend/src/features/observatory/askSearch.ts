/**
 * askSearch.ts — reading the address of the split window, /observatory/ask.
 *
 * What this is, in plain English: the ear opens /observatory/ask?conv=<id>
 * when she clicks a session waiting on her (notices.py on the server). The
 * page keeps the id only when it looks like a session id — letters, digits,
 * dots, dashes and underscores — so nothing else in the address reaches the
 * terrain or the chat. Used by routes/observatory_.ask.tsx; tested in
 * askSearch.test.ts.
 */

// The shape every session id has (today a timestamp like 2026-12-30.163749).
export const CONV_ID_PATTERN = /^[\w.-]{1,80}$/;

export function askSearch(raw: Record<string, unknown>): { conv?: string } {
  const conv = raw.conv;
  return typeof conv === 'string' && CONV_ID_PATTERN.test(conv) ? { conv } : {};
}
