/**
 * The journal page: one day at a time. Loads the day's cards (or its older
 * single-document page), shows them in a stream you can edit, tag, and add
 * to, and hosts everything that opens over it: the calendar, search, person
 * and thread popovers, dev notes, and the "n of N" find bar. Jumps between
 * days go through the URL (`?date=`), so back/forward work.
 *
 * Search mode: typing in the top bar's search box puts `?q=` (and any
 * filters) in the URL, and the pane shows SearchResults instead of the day.
 * Changing day, or "Open day" on a result, leaves search mode.
 *
 * Touches: `useJournalData.ts` (every fetch and save), `CardStream.tsx` /
 * `EntryCard.tsx` (the cards), `JournalSearchBar.tsx` + `SearchFilterRow.tsx` +
 * `SearchResults.tsx` (search), `CalendarOverlay.tsx`,
 * `JournalHeader.tsx`, and the popovers beside them.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { ToastStack } from '../../ui';
import { openConversationInPane } from '../../shell/paneConversation';
import { sessionLocation } from '../observatory/sessionLocation';
import { BlobEditor } from './BlobEditor';
import { CalendarOverlay } from './CalendarOverlay';
import type { CalendarMonth } from './calendarMath';
import { CardStream } from './CardStream';
import { ClearedTodosCard } from './ClearedTodosCard';
import { DevNotesPanel } from './DevNotesPanel';
import './entities.css';
import { buildEntityMatcher } from './entityHighlight';
import { FindBar } from './FindBar';
import { JournalHeader } from './JournalHeader';
import { JournalRail } from './JournalRail';
import { PersonPopover } from './PersonPopover';
import { JournalSearchBar } from './JournalSearchBar';
import { SearchFilterRow } from './SearchFilterRow';
import { SearchResults } from './SearchResults';
import { ThreadPopover } from './ThreadPopover';
import type { Card, SearchFilters } from './types';
import { resolveDayMode } from './types';
import {
  useAddCard,
  useAddNote,
  useClearedTodos,
  useCardTags,
  useDeleteCard,
  useJournalDates,
  useJournalDay,
  usePeople,
  useSaveJournalBlob,
  useServerDate,
  useThreads,
  useToasts,
  useUpdateCard,
} from './useJournalData';
import styles from './JournalPage.module.css';

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

interface PendingFind {
  date: string;
  slug: string;
}

/** A reply-context chip's date (or thread-less snippet) tap — land on the
 * parent entry once its day has rendered. Mirrors PendingFind's wait pattern
 * but scrolls/flashes a card element instead of highlighting entity spans. */
interface PendingScrollCard {
  date: string;
  cardId: string;
}

interface FindState {
  slug: string;
  name: string;
  current: number;
  total: number;
}

export function JournalPage() {
  const search = useSearch({ from: '/journal' });
  const navigate = useNavigate({ from: '/journal' });

  // Unscoped, alongside the /journal-scoped `navigate` above — used only for
  // the meta-row thread chips' cross-feature jump to a thread page (same
  // pattern as ThreadPopover/ThreadsPage's plain useNavigate()).
  const navigateTo = useNavigate();

  const serverDateQuery = useServerDate();
  const serverDate = serverDateQuery.data?.server_date ?? null;

  const currentDate = search.date && DATE_RE.test(search.date) ? search.date : serverDate;

  // No ?date in the URL yet — once we know "today" (server timezone is truth), reflect it.
  useEffect(() => {
    if (!search.date && serverDate) {
      void navigate({ search: { date: serverDate }, replace: true });
    }
  }, [search.date, serverDate, navigate]);

  function goTo(date: string) {
    void navigate({ search: { date } });
  }

  // What's being searched for, read from the URL ('' = not searching).
  const filters: SearchFilters = useMemo(
    () => ({ q: search.q ?? '', who: search.who ?? '', from: search.from ?? '', to: search.to ?? '' }),
    [search.q, search.who, search.from, search.to],
  );
  const searching = filters.q !== '';
  const activeFilterCount = [filters.who, filters.from, filters.to].filter(Boolean).length;
  const [filtersOpen, setFiltersOpen] = useState(activeFilterCount > 0);

  /** Change the search in the URL; empty values drop out of it. Starting a
   * search adds a history step (so Back returns to the day); refining one
   * replaces it, so Back doesn't walk through every word typed. */
  const setSearch = useCallback(
    (changes: Partial<SearchFilters>) => {
      void navigate({
        search: (prev) => {
          const next = { ...prev, ...changes };
          return {
            date: prev.date,
            q: next.q || undefined,
            who: next.who || undefined,
            from: next.from || undefined,
            to: next.to || undefined,
          };
        },
        replace: Boolean(search.q) && changes.q !== '',
      });
    },
    [navigate, search.q],
  );
  const setQuery = useCallback((q: string) => setSearch({ q }), [setSearch]);

  /** The reply-context chip's single tap target: queue the parent card to be
   * scrolled/flashed once its day is on screen, and navigate there unless
   * we're already on that date (still scrolls in that case — the effect
   * below fires on pendingScrollCard changing either way). */
  function jumpToReplySource(ctx: NonNullable<Card['reply_context']>) {
    setPendingScrollCard({ date: ctx.date, cardId: ctx.id });
    if (currentDate !== ctx.date) goTo(ctx.date);
  }

  const { toasts, push, dismiss } = useToasts();

  const [editingCardId, setEditingCardId] = useState<string | null>(null);
  const [blobFocused, setBlobFocused] = useState(false);
  // Mirrors the bottom composer's focused-or-has-draft state (reported via
  // CardStream's onBottomActiveChange) — it's always mounted, so it can't be
  // tracked with open/closed state like an editing card.
  const [bottomComposerActive, setBottomComposerActive] = useState(false);
  // Cards mid "removed · Undo" toast — hidden from the stream immediately but
  // not actually deleted server-side until the toast's timer fires (or the
  // whole page unmounts). Undo just clears the pending id; nothing was ever
  // sent to the server.
  const [pendingDeleteIds, setPendingDeleteIds] = useState<Set<string>>(new Set());
  const deleteTimers = useRef<Record<string, { timer: ReturnType<typeof setTimeout>; wasLastCard: boolean }>>({});
  const pausePolling = editingCardId !== null || blobFocused || bottomComposerActive;

  const dayQuery = useJournalDay(currentDate, pausePolling);
  // Same query the ClearedTodosCard uses (deduped by key) — the stream
  // interleaves the minute-stamped taps between entries.
  const clearedQuery = useClearedTodos(currentDate ?? null);
  const datesQuery = useJournalDates();
  const peopleQuery = usePeople();
  const threadsQuery = useThreads();

  const matcher = useMemo(
    () => buildEntityMatcher(peopleQuery.data?.people ?? [], threadsQuery.data?.threads ?? []),
    [peopleQuery.data, threadsQuery.data],
  );
  // Live-thread display names by slug — which journal-card tags earn a
  // meta-row thread chip, and what the chip says.
  const threadNames = useMemo(
    () => new Map((threadsQuery.data?.threads ?? []).map((t) => [t.id, t.name])),
    [threadsQuery.data],
  );
  // Day-counter chip labels by "counter-<slug>" tag — the thread chip's
  // sibling for counter note cells (routes/cards.py _counter_tags).
  const counterInfo = dayQuery.data?.cards.counters;
  const counterNames = useMemo(
    () => new Map(Object.entries(counterInfo ?? {}).map(([tag, c]) => [tag, c.label])),
    [counterInfo],
  );
  /** Counter chip tap → the counter's home: its Today sheet while active,
   * the Life Map's Retired card once retired. */
  function openCounter(tag: string) {
    const c = counterInfo?.[tag];
    if (!c) return;
    if (c.status === 'active') void navigateTo({ to: '/todos', search: { streak: c.slug } });
    else void navigateTo({ to: '/map' });
  }
  // Session titles by conversation id — the "✦ ⟨session⟩" chip on a card she
  // highlighted out of a conversation (routes/cards.py _session_titles).
  const sessionInfo = dayQuery.data?.cards.sessions;
  const sessionNames = useMemo(
    () => new Map(Object.entries(sessionInfo ?? {})),
    [sessionInfo],
  );
  /** Session chip tap → the room those words were said in. On the desktop
   * split that means the left pane, which keeps the journal on screen beside
   * it; everywhere else (phone, no pane mounted) it's the routed observatory
   * page — same fallback every other caller of openConversationInPane takes. */
  function openSession(convId: string) {
    if (openConversationInPane(convId)) return;
    void navigateTo(sessionLocation(convId));
  }
  const journalDates = useMemo(() => new Set(datesQuery.data?.dates ?? []), [datesQuery.data]);

  const updateCard = useUpdateCard(currentDate ?? '', push);
  const deleteCard = useDeleteCard(currentDate ?? '', push);
  const cardTags = useCardTags(currentDate ?? '', push);
  const addCard = useAddCard(currentDate ?? '', push);
  // A later note on a locked card: saved today, so it refreshes both days.
  const addNote = useAddNote(currentDate ?? '', serverDate ?? null, push);
  const saveBlobMutation = useSaveJournalBlob(currentDate ?? '', push);

  const UNDO_DELETE_MS = 5000;

  /** Delete confirmed — hide the card immediately, but don't actually call the
   * API yet. A "Removed · Undo" toast gives her UNDO_DELETE_MS to change her
   * mind; only once that elapses (or Undo isn't tapped) does the real
   * deleteCard mutation fire. */
  function requestDeleteCard(id: string, wasLastCard: boolean) {
    setPendingDeleteIds((cur) => new Set(cur).add(id));
    setEditingCardId((cur) => (cur === id ? null : cur));
    deleteTimers.current[id] = { timer: setTimeout(() => finalizeDelete(id), UNDO_DELETE_MS), wasLastCard };
    push('Entry removed', {
      tone: 'info',
      actionLabel: 'Undo',
      onAction: () => cancelPendingDelete(id),
      duration: UNDO_DELETE_MS,
    });
  }

  function finalizeDelete(id: string) {
    const pending = deleteTimers.current[id];
    delete deleteTimers.current[id];
    setPendingDeleteIds((cur) => {
      const next = new Set(cur);
      next.delete(id);
      return next;
    });
    deleteCard.mutate({ id, wasLastCard: pending?.wasLastCard ?? false });
  }

  function cancelPendingDelete(id: string) {
    const pending = deleteTimers.current[id];
    if (pending) {
      clearTimeout(pending.timer);
      delete deleteTimers.current[id];
    }
    setPendingDeleteIds((cur) => {
      const next = new Set(cur);
      next.delete(id);
      return next;
    });
  }

  // Page unmounting (navigating away from the journal entirely) — commit any
  // still-pending deletes rather than silently dropping them; the undo
  // window only makes sense while she can still see the toast.
  useEffect(() => {
    return () => {
      for (const id of Object.keys(deleteTimers.current)) finalizeDelete(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [calendarOpen, setCalendarOpen] = useState(false);
  const [calendarMonth, setCalendarMonth] = useState<CalendarMonth | null>(null);
  const [devNotesOpen, setDevNotesOpen] = useState(false);
  const [popoverSlug, setPopoverSlug] = useState<string | null>(null);
  const [threadPopoverId, setThreadPopoverId] = useState<string | null>(null);
  // Day just seeded via "Start today's page" — mount its BlobEditor in edit
  // mode with the cursor ready (legacy startToday() switched to Edit + focused).
  const [seededDate, setSeededDate] = useState<string | null>(null);

  const [pendingFind, setPendingFind] = useState<PendingFind | null>(null);
  const [pendingScrollCard, setPendingScrollCard] = useState<PendingScrollCard | null>(null);
  const [findState, setFindState] = useState<FindState | null>(null);
  const findMatchesRef = useRef<HTMLElement[]>([]);
  const bodyRef = useRef<HTMLDivElement | null>(null);

  const bundle = dayQuery.data;
  // A day from before the cards opens on its copied cards; "The hand-written
  // page" swaps in the page itself (the source) until she switches back or
  // goes to another day.
  const [pageShownFor, setPageShownFor] = useState<string | null>(null);
  const pageKept = Boolean(bundle?.cards.page_kept);
  const showingPage = pageKept && pageShownFor === currentDate;
  const dayMode = bundle ? resolveDayMode(bundle) : null;
  const mode = showingPage ? 'blob' : dayMode;

  function openCalendar() {
    if (currentDate) {
      const [y, m] = currentDate.split('-').map(Number);
      setCalendarMonth({ year: y, month: m - 1 });
    }
    setCalendarOpen(true);
  }

  function closeFind() {
    for (const el of findMatchesRef.current) el.classList.remove('find-current');
    findMatchesRef.current = [];
    setFindState(null);
  }

  function showFindMatch(i: number) {
    const matches = findMatchesRef.current;
    matches.forEach((el) => el.classList.remove('find-current'));
    const el = matches[i];
    if (!el) return;
    el.classList.add('find-current');
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function runFind(slug: string) {
    closeFind();
    if (!bodyRef.current) return;
    const matches = Array.from(bodyRef.current.querySelectorAll<HTMLElement>(`.entity[data-slug="${slug}"]`));
    if (!matches.length) return; // referenced by role only (e.g. "my landlord") — nothing to land on
    findMatchesRef.current = matches;
    showFindMatch(0);
    setFindState({ slug, name: matches[0].textContent || slug, current: 1, total: matches.length });
  }

  function findNext(dir: number) {
    const matches = findMatchesRef.current;
    if (!matches.length || !findState) return;
    const next = (findState.current - 1 + dir + matches.length) % matches.length;
    showFindMatch(next);
    setFindState({ ...findState, current: next + 1 });
  }

  // Land on the first mention once the target day has rendered.
  useEffect(() => {
    if (!pendingFind || !bundle || currentDate !== pendingFind.date || dayQuery.isFetching) return;
    const slug = pendingFind.slug;
    setPendingFind(null);
    requestAnimationFrame(() => runFind(slug));
  }, [pendingFind, bundle, currentDate, dayQuery.isFetching]);

  // Land on (and flash) the reply-context chip's parent card once its day
  // has rendered — fires immediately when already on that date, since
  // setPendingScrollCard still changes the dependency below.
  useEffect(() => {
    if (!pendingScrollCard || !bundle || currentDate !== pendingScrollCard.date || dayQuery.isFetching) return;
    const { cardId } = pendingScrollCard;
    setPendingScrollCard(null);
    requestAnimationFrame(() => {
      const el = bodyRef.current?.querySelector<HTMLElement>(`[data-card-id="${cardId}"]`);
      if (!el) return; // parent card deleted since — nothing to land on
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      el.classList.add('card-flash');
      setTimeout(() => el.classList.remove('card-flash'), 3000);
    });
  }, [pendingScrollCard, bundle, currentDate, dayQuery.isFetching]);

  /** Land on (and flash) one entry on its own day, leaving search mode if
   * on — "Open day" on a search result, and a ✎ edit row. The same jump the
   * reply-context chip makes. */
  function openSearchDay(date: string, cardId: string) {
    setPendingScrollCard({ date, cardId });
    goTo(date);
  }

  function onJournalMention(date: string, slug: string) {
    closeFind();
    setPendingFind({ date, slug });
    goTo(date);
  }

  function onBodyClick(e: MouseEvent<HTMLDivElement>) {
    // Threads first (their spans are .entity.entity-thread, so a plain
    // .entity check would swallow them) — same order as the legacy handler.
    const threadEl = (e.target as HTMLElement).closest<HTMLElement>('.entity-thread');
    const threadId = threadEl?.dataset.thread;
    if (threadId) {
      setThreadPopoverId(threadId);
      return;
    }
    const target = (e.target as HTMLElement).closest<HTMLElement>('.entity');
    const slug = target?.dataset.slug;
    if (slug) setPopoverSlug(slug);
  }

  /** Seed today's page with the standard header (what the keeper would write)
   * so a journal day can start without a keeper session — port of legacy
   * startToday(). The save invalidates the day query; the refetched content
   * flips the day into blob mode, where `seededDate` mounts it in edit mode. */
  function startToday() {
    if (!currentDate) return;
    // Matches the engine's default day legend (STREAM_DAY_LEGEND in _system/stream.py).
    const seed = `# ${currentDate}\n\n\`B = you | K = keeper\`\n\n---\n\n`;
    saveBlobMutation.mutate(seed, { onSuccess: () => setSeededDate(currentDate) });
  }

  if (!currentDate) {
    // No ?date and the server-date fetch failed — say so instead of a
    // permanent "Loading…".
    return (
      <div className={styles.page}>
        {serverDateQuery.isError ? (
          <div className={styles.error}>Couldn&apos;t load the journal.</div>
        ) : (
          <div className={styles.loading}>Loading…</div>
        )}
      </div>
    );
  }

  const savingCardId = updateCard.isPending
    ? (updateCard.variables?.id ?? null)
    : deleteCard.isPending
      ? (deleteCard.variables?.id ?? null)
      : null;

  // Cards not currently sitting behind a pending "Removed · Undo" toast.
  const visibleCards = bundle ? bundle.cards.cards.filter((c) => !pendingDeleteIds.has(c.id)) : [];

  return (
    <div className={styles.page}>
      <JournalHeader
        date={currentDate}
        prev={bundle?.journal.prev ?? null}
        next={bundle?.journal.next ?? null}
        isToday={!!serverDate && currentDate === serverDate}
        onPrev={() => bundle?.journal.prev && goTo(bundle.journal.prev)}
        onNext={() => bundle?.journal.next && goTo(bundle.journal.next)}
        onToday={() => serverDate && goTo(serverDate)}
        search={
          <JournalSearchBar
            query={filters.q}
            onQueryChange={setQuery}
            filtersOpen={filtersOpen}
            onToggleFilters={() => setFiltersOpen((open) => !open)}
            activeFilterCount={activeFilterCount}
          />
        }
        onOpenCalendar={openCalendar}
        onOpenDevNotes={() => setDevNotesOpen(true)}
      />

      {filtersOpen ? <SearchFilterRow filters={filters} onChange={setSearch} /> : null}

      <JournalRail onOpenPerson={setPopoverSlug} onError={push} />

      <div
        className={`${styles.body} ${mode === 'cards' && !searching ? styles.bodyCards : ''}`}
        ref={bodyRef}
        onClick={onBodyClick}
      >
        {searching ? (
          <SearchResults
            filters={filters}
            matcher={matcher}
            threadNames={threadNames}
            counterNames={counterNames}
            onOpenThread={(slug) => void navigateTo({ to: '/threads/$slug', params: { slug } })}
            onOpenCounter={openCounter}
            onOpenDay={openSearchDay}
          />
        ) : dayQuery.isLoading ? (
          <div className={styles.loading}>Loading…</div>
        ) : !bundle ? (
          // Error only when there's nothing to show — a failed background poll
          // (dayQuery.isError with data still cached) must not blank a working day.
          <div className={styles.error}>Couldn&apos;t load this day.</div>
        ) : (
          <>
            {mode === 'empty' ? (
              <div className={styles.empty}>
                No entries yet.
                {serverDate && currentDate === serverDate ? (
                  <button
                    type="button"
                    className={styles.startDay}
                    onClick={startToday}
                    disabled={saveBlobMutation.isPending}
                    data-track="day-start"
                  >
                    &#9999;&#65039; Start today&apos;s page
                  </button>
                ) : null}
              </div>
            ) : null}

            {pageKept ? (
              <button
                type="button"
                className={styles.pageToggle}
                onClick={() => setPageShownFor(showingPage ? null : currentDate)}
                data-track="day-page-toggle"
              >
                {showingPage ? 'Back to the cards' : 'The hand-written page'}
              </button>
            ) : null}

            {mode === 'blob' ? (
              <BlobEditor
                key={currentDate}
                initialContent={bundle.journal.content}
                matcher={matcher}
                save={(content) => saveBlobMutation.mutateAsync(content)}
                onFocusChange={setBlobFocused}
                initialMode={seededDate === currentDate ? 'edit' : 'read'}
              />
            ) : null}

            <ClearedTodosCard date={currentDate} />

            {mode === 'cards' ? (
              <CardStream
                cards={visibleCards}
                markers={clearedQuery.data?.marked_items ?? []}
                editingCardId={editingCardId}
                savingCardId={savingCardId}
                matcher={matcher}
                onEdit={setEditingCardId}
                onCancel={() => setEditingCardId(null)}
                onSave={(id, body) => updateCard.mutate({ id, body }, { onSuccess: () => setEditingCardId(null) })}
                onConfirmDelete={(id) => requestDeleteCard(id, visibleCards.length === 1)}
                onNavigateDate={goTo}
                onPersonClick={setPopoverSlug}
                onReplyContext={jumpToReplySource}
                threadNames={threadNames}
                onOpenThread={(slug) => void navigateTo({ to: '/threads/$slug', params: { slug } })}
                onAddTag={cardTags.add}
                onRemoveTag={cardTags.remove}
                counterNames={counterNames}
                onOpenCounter={openCounter}
                sessionNames={sessionNames}
                onOpenSession={openSession}
                retirements={dayQuery.data?.cards.retirements ?? []}
                edits={dayQuery.data?.cards.edits ?? []}
                onOpenEdited={openSearchDay}
                today={serverDate ?? null}
                noteSavingCardId={addNote.isPending ? (addNote.variables?.on ?? null) : null}
                onAddNote={async (id, body) => {
                  try {
                    await addNote.mutateAsync({ on: id, body });
                    setEditingCardId((cur) => (cur === id ? null : cur));
                    push('Note added to today', { tone: 'info' });
                    return true;
                  } catch {
                    return false;
                  }
                }}
                addSaving={addCard.isPending}
                onComposeSave={
                  pageKept
                    ? undefined
                    : async (body) => {
                        try {
                          await addCard.mutateAsync({ position: 'bottom', body });
                          return true;
                        } catch {
                          return false;
                        }
                      }
                }
                onBottomActiveChange={setBottomComposerActive}
              />
            ) : null}
          </>
        )}
      </div>

      {calendarMonth ? (
        <CalendarOverlay
          open={calendarOpen}
          onClose={() => setCalendarOpen(false)}
          month={calendarMonth}
          onMonthChange={setCalendarMonth}
          journalDates={journalDates}
          today={serverDate ?? currentDate}
          selected={currentDate}
          onSelect={(date) => {
            setCalendarOpen(false);
            goTo(date);
          }}
        />
      ) : null}

      <DevNotesPanel open={devNotesOpen} onClose={() => setDevNotesOpen(false)} onError={push} />

      <PersonPopover slug={popoverSlug} onClose={() => setPopoverSlug(null)} onJournalMention={onJournalMention} />

      <ThreadPopover id={threadPopoverId} onClose={() => setThreadPopoverId(null)} onNavigateDate={goTo} />

      {findState ? (
        <FindBar
          name={findState.name}
          current={findState.current}
          total={findState.total}
          onPrev={() => findNext(-1)}
          onNext={() => findNext(1)}
          onClose={closeFind}
        />
      ) : null}

      <ToastStack toasts={toasts} onDismiss={dismiss} />
    </div>
  );
}
