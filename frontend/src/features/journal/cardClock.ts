/**
 * A card's time of day, as far as it is known.
 *
 * Most cards were stamped the moment she said them, so their time is exact.
 * Cards copied out of the journal's hand-written days from before the cards
 * (scripts/journal_backfill.py) only know what the old page or her chat knew:
 * the server says so in `clock` — 'exact', 'about' (placed from the page's own
 * clock marks, shown with a ~) or 'none' (only the date; the time part of `ts`
 * is just an ordering counter and is never shown).
 *
 * String slicing only, no Date() — the house convention for card times.
 * Used by EntryCard.tsx (journal, search) and ThreadJournalPage.tsx.
 */
export type CardClock = 'exact' | 'about' | 'none';

/** "8:46 AM" from "YYYY-MM-DD HH:MM:SS"; "~8:46 AM" when approximate; "" when
 * only the date is known. */
export function cardClock(ts: string, clock: CardClock = 'exact'): string {
  if (clock === 'none') return '';
  const hour = parseInt(ts.slice(11, 13), 10);
  const minute = ts.slice(14, 16);
  if (Number.isNaN(hour)) return '';
  const time = `${hour % 12 || 12}:${minute} ${hour >= 12 ? 'PM' : 'AM'}`;
  return clock === 'about' ? `~${time}` : time;
}
