/*
 * CardStream — one journal day as a column of cards.
 *
 * Shows the day's header cards (kind "context") on top, then her and the
 * Keeper's lines in time order, with to-do ticks, retired day counts and
 * edits woven in between at the minute they happened. Ends in the composer
 * for a new entry. Each card is drawn by EntryCard.tsx (or RefCard.tsx for a
 * reference); the cards come from routes/cards.py.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '../../ui';
import { ComposerGrip, useComposerGrip } from '../../ui/ComposerGrip';
import { keepBottomOnResize } from '../../ui/keepBottomOnResize';
import type { MarkedTodo } from '../../api/endpoints';
import { fmtTime } from '../todos/todoHelpers';
import type { EntityMatcher } from './entityHighlight';
import { EntryCard } from './EntryCard';
import { RefCard } from './RefCard';
import type { Card, CardEdit, StreakRetirement } from './types';
import styles from './CardStream.module.css';

export interface CardStreamProps {
  cards: Card[];
  /** This day's to-do completion moments — woven between entries by
   * time-of-day. Each sits at the most precise moment she's claimed
   * (edited finished time, else the tap minute). Computed overlay, not
   * cards: nothing is minted, an un-check makes the footprint vanish. */
  markers?: MarkedTodo[];
  editingCardId: string | null;
  savingCardId: string | null;
  matcher: EntityMatcher;
  onEdit: (id: string) => void;
  onCancel: () => void;
  onSave: (id: string, body: string) => void;
  onConfirmDelete: (id: string) => void;
  /** Passed through to "ref" cards' date chips. */
  onNavigateDate: (date: string) => void;
  /** Passed through to "ref" cards' person chips. */
  onPersonClick: (slug: string) => void;
  /** Passed through to entry cards' reply-context chip. */
  onReplyContext: (ctx: NonNullable<Card['reply_context']>) => void;
  /** Live-thread names by slug, for entry cards' meta-row thread chips. */
  threadNames: ReadonlyMap<string, string>;
  /** Passed through to entry cards' meta-row thread chips. */
  onOpenThread: (slug: string) => void;
  /** Day-counter labels by "counter-<slug>" tag, for note-cell chips. */
  counterNames?: ReadonlyMap<string, string>;
  /** Passed through to entry cards' counter chips. */
  onOpenCounter?: (tag: string) => void;
  /** Passed through to entry cards' edit-mode tag editor. */
  onAddTag?: (id: string, tag: string) => void;
  /** Passed through to entry cards' edit-mode tag editor. */
  onRemoveTag?: (id: string, tag: string) => void;
  /** Session titles by conversation id, for the "pulled from this room" chip. */
  sessionNames?: ReadonlyMap<string, string>;
  /** Passed through to entry cards' session chips. */
  onOpenSession?: (convId: string) => void;
  /** Day counters retired on this day — woven as ⏹ rows, todo-marker style. */
  retirements?: StreakRetirement[];
  /** Edits made this day to entries from other days — woven as ✎ rows. */
  edits?: CardEdit[];
  /** A ✎ row tapped: jump to the edited entry on its own day. Also what a
   * tapped "note added later" does — jump to that note on its own day. */
  onOpenEdited?: (date: string, cardId: string) => void;
  /** The server's today — the lock line's "today" / "tomorrow". */
  today?: string | null;
  /** Save a later note on a locked card (passed through to entry cards). */
  onAddNote?: (id: string, body: string) => Promise<boolean>;
  /** The card whose note is saving right now, if any. */
  noteSavingCardId?: string | null;
  addSaving: boolean;
  /** Resolves true on a successful save; the composer clears its draft on
   * success. New notes always append to the end of the day. */
  /** Saves a new entry from the bottom box. Absent on a day from before the
   * cards: nothing new is added to a past day (a note on a card goes on
   * today's page instead), so the box isn't shown. */
  onComposeSave?: (body: string) => Promise<boolean>;
  /** The bottom composer is always mounted, so polling can't key off a
   * "composing" flag — fires whenever its focused-or-has-draft state
   * changes so the parent can fold it into the same pause condition. */
  onBottomActiveChange: (active: boolean) => void;
}

/** "Thu, Sep 18" — the edited entry's day on a ✎ row. Display only. */
function formatMarkerDay(day: string): string {
  const date = new Date(`${day}T12:00:00`);
  return Number.isNaN(date.getTime())
    ? day
    : date.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
}

interface BottomComposerProps {
  saving: boolean;
  onSave: (body: string) => Promise<boolean>;
  onActiveChange: (active: boolean) => void;
}

/** Nearest ancestor that actually scrolls — the journal scrolls inside the
 * page div (overflow-y: auto), not the window, so scroll compensation has
 * to target it directly. */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const { overflowY } = getComputedStyle(p);
    if (overflowY === 'auto' || overflowY === 'scroll') return p;
  }
  return null;
}

/**
 * Always-open composer at the end of the stream — no dashed prompt to tap
 * through first, since a note at the end of the day is the common case.
 * The wrapper is position: sticky, so it rides the bottom edge of the
 * scroller while she's reading higher up and settles into normal flow at
 * the true bottom of the day. Textarea + Save sit side by side; the
 * textarea starts at the Save button's height and auto-grows with the
 * draft, up to the screen's room above it; once it has grown, a grip on top
 * lets her drag it shorter to read the day behind it (ui/ComposerGrip.tsx).
 * Saving clears the draft but leaves the composer mounted.
 */
function BottomComposer({ saving, onSave, onActiveChange }: BottomComposerProps) {
  const [draft, setDraft] = useState('');
  const [focused, setFocused] = useState(false);
  const taRef = useRef<HTMLTextAreaElement | null>(null);
  const wasActive = useRef(false);
  const [fitTick, setFitTick] = useState(0);
  // Refit when the keyboard opens or closes: the room changed, not the text.
  const refit = useCallback(() => setFitTick((n) => n + 1), []);
  // 110px stays clear above a full-screen box: the journal header and a
  // sliver of the day.
  const grip = useComposerGrip(taRef, { reservePx: 110, extraPx: 2, refit });

  // Keep the day's latest cards beside the box when the stream itself gets
  // shorter or taller — the phone keyboard opening or closing — unless she's
  // editing a card higher up, which then stays put. See ui/keepBottomOnResize.ts.
  useEffect(() => {
    const sc = taRef.current ? scrollParent(taRef.current) : null;
    if (!sc) return;
    return keepBottomOnResize(sc);
  }, []);

  useEffect(() => {
    if (!taRef.current) return;
    const ta = taRef.current;
    const sc = scrollParent(ta);
    const wasAtBottom = sc ? sc.scrollHeight - sc.scrollTop - sc.clientHeight < 4 : false;
    // An emptied box (just saved) forgets her dragged size.
    if (!draft) grip.release();
    ta.style.height = 'auto';
    // Floor at the Save button's height (--tap-target, 44px) so the empty
    // row reads as one compact line; +2 covers the top/bottom borders that
    // scrollHeight doesn't include. The grip's cap holds it under the
    // screen's room, or under her dragged size.
    ta.style.height = `${Math.max(44, grip.fit(ta.scrollHeight + 2))}px`;
    // At the end of the day, growth pushes the cards up — stay glued to the
    // bottom. Mid-page, the sticky dock is already pinned to the viewport's
    // bottom edge, so no compensation is needed there.
    if (wasAtBottom && sc) sc.scrollTop = sc.scrollHeight;
  }, [draft, fitTick, grip.fit, grip.release]);

  const active = focused || draft.trim().length > 0;
  useEffect(() => {
    if (wasActive.current === active) return;
    wasActive.current = active;
    onActiveChange(active);
  }, [active, onActiveChange]);

  async function handleSave() {
    const ok = await onSave(draft);
    if (ok) setDraft('');
  }

  return (
    // data-bottom-dock: this box is the stream's bottom edge, so typing here
    // keeps the newest cards beside it (ui/keepBottomOnResize.ts).
    <div className={styles.dock} data-bottom-dock>
      <ComposerGrip grip={grip} />
      <div className={styles.composerRow}>
        <textarea
          ref={taRef}
          className={styles.editArea}
          // Textareas default to rows=2, and scrollHeight can never
          // measure smaller than that intrinsic height — without rows=1
          // the auto-size floor silently becomes two lines (~68px).
          rows={1}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          placeholder="Note for the end of the day…"
          disabled={saving}
        />
        <Button
          variant="primary"
          data-track="compose-save"
          onClick={(e) => {
            e.stopPropagation();
            void handleSave();
          }}
          disabled={saving || !draft.trim()}
        >
          Save
        </Button>
      </div>
    </div>
  );
}

/** Context cards first (dashed/italic/muted), then the rest in their original
 * ts/id order, with the always-open sticky composer at the end. */
export function CardStream({
  cards,
  markers = [],
  editingCardId,
  savingCardId,
  matcher,
  onEdit,
  onCancel,
  onSave,
  onConfirmDelete,
  onNavigateDate,
  onPersonClick,
  onReplyContext,
  threadNames,
  onOpenThread,
  counterNames,
  onOpenCounter,
  onAddTag,
  onRemoveTag,
  sessionNames,
  onOpenSession,
  retirements = [],
  edits = [],
  onOpenEdited,
  today,
  onAddNote,
  noteSavingCardId = null,
  addSaving,
  onComposeSave,
  onBottomActiveChange,
}: CardStreamProps) {
  // The day's headers, minus any a later header corrects. A correction is a
  // context card linked as a `note` on another context card (a wrong header
  // that locked can't be edited). Same rule as the day file's
  // superseded_context_ids in tools/stream/stream.py.
  const context = useMemo(() => {
    const headers = cards.filter((c) => c.kind === 'context');
    const headerIds = new Set(headers.map((c) => c.id));
    const corrected = new Set(
      headers.flatMap((c) => (c.note_on && headerIds.has(c.note_on) ? [c.note_on] : [])),
    );
    return headers.filter((c) => !corrected.has(c.id));
  }, [cards]);
  const lines = useMemo(() => cards.filter((c) => c.kind !== 'context'), [cards]);

  // Stable weave: each marker slots before the first entry whose
  // time-of-day is later than the tap — entries never reorder. Card ts is
  // "YYYY-MM-DD HH:MM:SS", markers carry "HH:MM"; sliced string compare is
  // exact ("14:30" < "14:30:22" ✓). Taps after the last entry trail the day,
  // as do timeless retirement rows ("99:99" sorts past any clock).
  const woven = useMemo(() => {
    type Woven =
      | { kind: 'card'; card: Card }
      | { kind: 'marker'; marker: MarkedTodo }
      | { kind: 'retire'; retire: StreakRetirement }
      | { kind: 'edit'; edit: CardEdit };
    const out: Woven[] = [];
    const pending: Array<{ time: string; item: Woven }> = [
      ...markers.map((m) => ({ time: m.time, item: { kind: 'marker', marker: m } as Woven })),
      ...retirements.map((r) => ({ time: r.time ?? '99:99', item: { kind: 'retire', retire: r } as Woven })),
      ...edits.map((e) => ({ time: e.edited_at.slice(11, 16), item: { kind: 'edit', edit: e } as Woven })),
    ].sort((a, b) => a.time.localeCompare(b.time));
    for (const card of lines) {
      const t = card.ts.slice(11, 16);
      while (pending.length && pending[0].time <= t) {
        out.push((pending.shift() as { item: Woven }).item);
      }
      out.push({ kind: 'card', card });
    }
    for (const p of pending) out.push(p.item);
    return out;
  }, [lines, markers, retirements, edits]);

  function renderCard(card: Card) {
    return card.kind === 'ref' ? (
      <RefCard
        key={card.id}
        card={card}
        editing={editingCardId === card.id}
        saving={savingCardId === card.id}
        matcher={matcher}
        onEdit={onEdit}
        onCancel={onCancel}
        onSave={onSave}
        onConfirmDelete={onConfirmDelete}
        onNavigateDate={onNavigateDate}
        onPersonClick={onPersonClick}
      />
    ) : (
      <EntryCard
        key={card.id}
        card={card}
        editing={editingCardId === card.id}
        saving={savingCardId === card.id}
        matcher={matcher}
        onEdit={onEdit}
        onCancel={onCancel}
        onSave={onSave}
        onConfirmDelete={onConfirmDelete}
        onReplyContext={onReplyContext}
        threadNames={threadNames}
        onOpenThread={onOpenThread}
        counterNames={counterNames}
        onOpenCounter={onOpenCounter}
        onAddTag={onAddTag}
        onRemoveTag={onRemoveTag}
        sessionNames={sessionNames}
        onOpenSession={onOpenSession}
        today={today}
        onAddNote={onAddNote}
        noteSaving={noteSavingCardId === card.id}
        onOpenCard={onOpenEdited}
      />
    );
  }

  return (
    <div className={styles.stream}>
      {context.map(renderCard)}
      {woven.map((w) =>
        w.kind === 'card' ? (
          renderCard(w.card)
        ) : w.kind === 'marker' ? (
          <div key={`marked-${w.marker.id}`} className={styles.marker}>
            <span className={styles.markerCheck} aria-hidden="true">
              &#10003;
            </span>
            <span className={styles.markerText}>{w.marker.text}</span>
            <span className={styles.markerTime}>{fmtTime(w.marker.time)}</span>
          </div>
        ) : w.kind === 'edit' ? (
          // An edit made today to an entry from another day: the change shows
          // on the date it happened, and tapping it goes to the entry.
          <button
            key={`edited-${w.edit.card_id}`}
            type="button"
            className={`${styles.marker} ${styles.markerButton}`}
            onClick={() => onOpenEdited?.(w.edit.card_day, w.edit.card_id)}
            data-track="journal-edit-marker"
          >
            <span className={styles.markerCheck} aria-hidden="true">
              &#9998;
            </span>
            <span className={styles.markerText}>
              edited an entry from {formatMarkerDay(w.edit.card_day)}: “{w.edit.snippet}”
            </span>
            <span className={styles.markerTime}>{fmtTime(w.edit.edited_at.slice(11, 16))}</span>
          </button>
        ) : (
          <div key={`retired-${w.retire.slug}`} className={styles.marker}>
            <span className={styles.markerCheck} aria-hidden="true">
              &#9209;
            </span>
            <span className={styles.markerText}>
              retired day count: {w.retire.label} — Day {w.retire.days}
              {w.retire.note ? <span className={styles.markerNote}>“{w.retire.note}”</span> : null}
            </span>
            {w.retire.time ? <span className={styles.markerTime}>{fmtTime(w.retire.time)}</span> : null}
          </div>
        ),
      )}
      {onComposeSave ? (
        <BottomComposer saving={addSaving} onSave={onComposeSave} onActiveChange={onBottomActiveChange} />
      ) : null}
    </div>
  );
}
