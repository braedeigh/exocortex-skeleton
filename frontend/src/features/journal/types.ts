/**
 * types.ts — shapes for the journal API (server.py journal routes,
 * routes/cards.py, routes/entities.py, routes/devnotes.py). Field names
 * match the backend responses exactly; never rename/change a field here
 * without a corresponding backend change.
 */
import type { CardClock } from './cardClock';

export interface JournalDay {
  date: string;
  content: string;
  prev: string | null;
  next: string | null;
  error?: string;
}

/** Who a card is from: B = the owner, K = the Keeper, S = the system (a
 * reminder the app sent into the Keeper's chat — neither of theirs). */
export type CardWho = 'B' | 'K' | 'S';

export interface Card {
  id: string;
  who: CardWho;
  /** "YYYY-MM-DD HH:MM:SS" — always sliced as a string, never Date-parsed. */
  ts: string;
  /** How far to trust `ts`'s time of day (cardClock.ts). Absent = exact. */
  clock?: CardClock;
  reply_to?: string | null;
  tags: string[];
  /** "line" | "context" | "ref" | "" */
  kind: string;
  body: string;
  /**
   * Target strings for a "ref" card (keeper-authored annotation): each is
   * either a journal date "YYYY-MM-DD" or a vault-relative file path (e.g.
   * "people/fern.md", "THREADS.md"). Always present (default []); only
   * meaningful when kind === "ref". See refTargets.ts for classification.
   */
  refs: string[];
  /**
   * Day-view-only enrichment (routes/cards.py get_cards) for a card that
   * carries a `reply_to`: the parent card's date + a truncated (~12-word)
   * snippet of its body. Absent when the card has no reply_to; null when the
   * parent card no longer exists on disk. Not present on add/update
   * responses — only the day GET enriches.
   */
  reply_context?: { id: string; date: string; snippet: string; link?: 'answers' | 'note' } | null;
  /**
   * The observatory conversation this card was highlighted out of (stream.py's
   * `session` frontmatter field), or null/absent for the vast majority of cards
   * — the ones that came in through ordinary capture. Its title comes back
   * separately in `CardsResponse.sessions`, and together they're the "from
   * ⟨session⟩" chip that opens the room back up.
   */
  session?: string | null;
  /**
   * When the card's text was last changed ("YYYY-MM-DD HH:MM:SS"), or
   * null/absent if it never was. Shown as an "edited" chip that opens the
   * card's history (EditHistorySheet.tsx); the old text lives in the edit log.
   */
  edited?: string | null;
  /**
   * The 24-hour window (docs/journal-database.md rule 2): true while the card
   * can still be edited or deleted — 24 hours from when it was saved, by the
   * server's clock. Once false, the card only takes notes (and labels).
   */
  editable?: boolean;
  /** When the window closes, "YYYY-MM-DD HH:MM:SS" — the "locks at …" line. */
  locks_at?: string | null;
  /** The card this one is a later note on (a `note` link), or null. When set,
   * `reply_context` describes that card with `link: 'note'`. */
  note_on?: string | null;
  /** Day-view-only: notes added to this card later, oldest first — the
   * "N notes added later" row under an old card. */
  notes?: CardNote[];
}

/** One note added to a card later (routes/cards.py _notes_on). */
export interface CardNote {
  id: string;
  /** The note's own day — where tapping it goes. */
  date: string;
  ts: string;
  snippet: string;
}

/** POST /api/cards/meta — window + later notes for cards shown off their
 * day page (the thread page). Ids that aren't live cards are absent. */
export interface CardsMetaResponse {
  cards: Record<string, { editable: boolean; locks_at: string | null; note_on: string | null; notes: CardNote[] }>;
}

export interface CardsResponse {
  date: string;
  editable: boolean;
  /** A day from before the cards whose lines were copied into cards
   * (scripts/journal_backfill.py): it opens on its cards, and its
   * hand-written page is kept as the source, one tap away. */
  page_kept?: boolean;
  cards: Card[];
  /**
   * Day-counter tag -> chip info (routes/cards.py _counter_tags): a card
   * tagged "counter-<slug>" is one of that counter's note cells and earns a
   * meta-row chip linking back to the counter — the Today streak sheet while
   * active, the Life Map's Retired card once retired.
   */
  counters?: Record<string, { label: string; slug: string; status: 'active' | 'retired' }>;
  /**
   * Conversation id -> title, for the sessions this day's cards were
   * highlighted out of (routes/cards.py _session_titles). A card whose session
   * has since been deleted simply isn't in here and shows no chip.
   */
  sessions?: Record<string, string>;
  /**
   * Day counters retired on this day (routes/streaks.py retirements_for) —
   * the web weave of the rendered markdown's "⏹ retired day count" lines.
   */
  retirements?: StreakRetirement[];
  /**
   * Edits made on this day to entries from other days (routes/cards.py
   * _edits_made_on) — woven into the stream as "✎ edited an entry from …"
   * rows that jump to the entry.
   */
  edits?: CardEdit[];
}

/** One "✎ edited an entry from …" row in the day stream. */
export interface CardEdit {
  card_id: string;
  /** The edited entry's own day. */
  card_day: string;
  /** When the edit was made, "YYYY-MM-DD HH:MM:SS". */
  edited_at: string;
  /** The start of the entry's new text. */
  snippet: string;
}

/** GET /api/cards/<id>/history — every change to one card, oldest first. */
export interface CardHistoryResponse {
  id: string;
  versions: { edited_at: string; by: string | null; before: string; after: string }[];
}

/** One "⏹ retired day count" row in the day stream. */
export interface StreakRetirement {
  slug: string;
  label: string;
  /** Final count, frozen at retired_on - since. */
  days: number;
  /** 'HH:MM', or null (legacy) — timeless rows trail the day. */
  time: string | null;
  note: string | null;
}

export interface Person {
  id: string;
  name: string;
  file: string;
  tags: string[];
  aliases: string[];
}

export interface PeopleResponse {
  people: Person[];
}

export interface PersonFacts {
  relationship?: string;
  age?: string;
  lives?: string;
  work?: string;
  [key: string]: string | undefined;
}

export interface PersonDetail {
  id: string;
  name: string;
  file: string;
  aliases: string[];
  tags: string[];
  blurb: string;
  facts: PersonFacts;
  entries?: unknown;
}

export interface Mention {
  file: string;
  date: string;
  label: string;
  snippet: string;
}

export interface BacklinksStats {
  first_date: string;
  last_date: string;
  days: number;
  last: string;
}

export interface BacklinksResponse {
  name: string;
  person: PersonDetail | null;
  mentions: Mention[];
  stats: BacklinksStats | null;
}

/**
 * GET /api/threads roster entry (routes/threads.py threads_list).
 * `fronts`/`parents`/`kind`/`status` are the threads-architecture.md §3 DAG
 * fields — all optional/empty-array-safe because the live vault's threads
 * predate the migration (§9) and carry none of them yet: every node is
 * currently a parentless root with no fronts and no kind. First element of
 * `fronts`/`parents` is primary (ownership / breadcrumb respectively).
 */
export interface Thread {
  id: string;
  name: string;
  file: string;
  aliases: string[];
  /** Life-domain tags (front ids from data/fronts.json); missing/[] if untagged. */
  fronts?: string[];
  /** Parent thread slugs — 0+, DAG not tree; missing/[] means it's a root. */
  parents?: string[];
  /** "standing" | "arc" | null/undefined (unset on un-migrated threads). */
  kind?: string | null;
  /** "" | "seedling" | "active" | "dormant" | "retired" | undefined. */
  status?: string;
  /** The thread's cast — `people:` slugs resolved to display names
   * (routes/threads.py `_resolve_cast`); missing/[] if it names no one. */
  people?: ThreadCastMember[];
}

/** One cast member on a thread — `people:` slug resolved to a display name
 * (routes/threads.py `_resolve_cast`): the person file's H1 if it resolves,
 * else a title-cased fallback of the slug. */
export interface ThreadCastMember {
  slug: string;
  name: string;
}

export interface ThreadsResponse {
  threads: Thread[];
}

/** One node in GET /api/threads/tree's `nodes` map (routes/threads.py
 * threads_tree) — same membership/lifecycle fields as `Thread` plus the
 * derived `children` edge list; no `id`/`file`/`aliases` (keyed by slug in
 * the parent map instead). `people` here is the raw cast slug list (cheap —
 * the tree view is structural; name resolution happens on the roster/detail
 * endpoints only). */
export interface ThreadTreeNode {
  name: string;
  fronts: string[];
  parents: string[];
  people: string[];
  kind: string | null;
  status: string;
  children: string[];
}

/** GET /api/threads/tree — the derived parent/child DAG (threads-architecture.md
 * §7), rebuilt fresh from `parents:` edges on every request, never stored. */
export interface ThreadsTreeResponse {
  roots: string[];
  nodes: Record<string, ThreadTreeNode>;
}

/**
 * One routable source chip on a thread fact-card (routes/threads.py
 * _classify_source): kind "journal" navigates in-app to `val` (a
 * YYYY-MM-DD date), kind "keeper" opens the Files tab on `val` (a
 * vault-relative path).
 */
export interface ThreadSource {
  ref: string;
  kind: 'journal' | 'keeper';
  val: string;
  label: string;
}

/** One fact-card: a short statement + the sources it came from. */
export interface ThreadFactCard {
  heading: string;
  text: string;
  sources: ThreadSource[];
}

/** GET /api/thread?name=<slug|name|alias> (routes/threads.py thread_detail).
 * `status` is always present here (parse_thread defaults it to "" — unlike
 * the optional `Thread.status`, which some construction sites omit). */
export interface ThreadDetail extends Thread {
  status: string;
  cards: ThreadFactCard[];
  /** {slug: resolved} for each entry in `people` — whether /person/<slug>
   * would actually resolve (entities.resolve_person), a sibling map rather
   * than a field folded into each cast entry so it can't disturb the
   * `{slug, name}` shape other callers of `people` already assert on. Used
   * by the wiki's per-thread page to render an unresolved cast member as a
   * muted redlink (WikiHome's same redlink convention for people). */
  peopleResolved?: Record<string, boolean>;
}

/** One journal-pool card in a thread's journal stream (routes/threads.py
 * thread_journal). Distinct from `Card` (the day-editor's shape) — this is
 * read-only, id-scoped, and always carries its own date/who/text. */
export interface ThreadJournalCardEntry {
  kind: 'card';
  id: string;
  /** "YYYY-MM-DD" — the id's date prefix. */
  date: string;
  /** "YYYY-MM-DD HH:MM:SS" — sliced as a string, never Date-parsed. */
  ts: string;
  /** How far to trust `ts`'s time of day (cardClock.ts). Absent = exact. */
  clock?: CardClock;
  who: CardWho;
  text: string;
  /** The parent card's id, or null — a card whose reply_to matches another
   * CARD entry's id in this same journal stream renders as that entry's
   * margin note (routes/threads.py thread_journal / ThreadJournalPage). */
  reply_to: string | null;
  /** True iff this card's ts is within the rolling last 24 hours (server-
   * computed, routes/threads.py `_card_editable` — never the client's Date).
   * Editable cards get in-place edit/delete; older ones only get "+ note". */
  editable: boolean;
}

/** A bare-day citation (predates the card pool, or a `` `YYYY-MM-DD` `` source
 * with no specific card) — a placeholder row pointing at that whole day. */
export interface ThreadJournalDayEntry {
  kind: 'day';
  date: string;
  /** The citing fact-card's heading; "" if it had none. */
  label: string;
  /**
   * Bounded mention-windowed excerpts pulled from that day's pre-card-pool
   * markdown blob (routes/threads.py thread_journal / _mention_excerpts) —
   * only populated when the date has no pool card at all; [] when it has
   * pool cards, the blob file is missing/empty, or it doesn't mention the
   * thread. Each string already carries its own leading/trailing "…" where
   * it was clipped.
   */
  excerpts: string[];
}

export type ThreadJournalEntry = ThreadJournalCardEntry | ThreadJournalDayEntry;

/** GET /api/thread/<slug>/journal (routes/threads.py thread_journal) — the
 * thread's whole journal stream (tagged ∪ cited, deduped, ascending). */
export interface ThreadJournalResponse {
  thread: {
    id: string;
    name: string;
    status: string;
    kind: string | null;
    fronts: string[];
    /** Name/alias terms this thread's own mentions are found by — both the
     * server's mention-matching (routes/threads.py thread_journal) and the
     * client's self-mention highlighting (ThreadJournalPage). */
    aliases: string[];
    people: ThreadCastMember[];
  };
  entries: ThreadJournalEntry[];
}

/** One summary written of a thread (routes/threads.py thread_summaries). */
export interface ThreadSummary {
  id: number;
  /** "keeper", or "cricket:<name>" for a night helper. */
  author: string;
  /** "YYYY-MM-DDTHH:MM:SS", local time — sliced as a string, never Date-parsed. */
  written_at: string;
  body: string;
  /** Card ids ("2026-07-08.1841b") and bare days it was based on. */
  based_on: string[];
  /** The status the thread moved to ("dormant", "retired", "active"), when
   * that move is why this summary was written; otherwise null. */
  status: string | null;
}

/** GET /api/thread/<slug>/summaries — newest first. */
export interface ThreadSummariesResponse {
  summaries: ThreadSummary[];
}

export interface DevNote {
  id: string;
  text: string;
  created: string;
  /** Green-lit for the night crew (routes/nightcrew.py) — seeds the moon. */
  night?: boolean;
  /** Questions a night-crew worker left when the note wasn't clear enough to
   * act on. Editing the note answers them (the server clears this field) and
   * re-queues it for the next night. */
  night_questions?: string;
}

export interface DevNotesResponse {
  tab: string;
  notes: DevNote[];
}

/** GET /api/devnotes/all and /api/ideanotes/all — every tab's notes at once,
 * keyed by tab name. Backs the /notes browser page. */
export interface AllNotesResponse {
  tabs: Record<string, DevNote[]>;
}

/** Combined day fetch (journal blob + cards), what useJournalDay returns. */
export interface JournalDayBundle {
  journal: JournalDay;
  cards: CardsResponse;
}

export type DayMode = 'cards' | 'blob' | 'empty';

/**
 * Decide how a day should render, per the spec:
 *  - card-stream mode: editable && cards.length > 0, or a day from before
 *    the cards whose lines were copied into cards (page_kept)
 *  - empty post-cutover day: editable && cards.length === 0 && !content
 *  - markdown-blob mode: everything else (pre-cutover, or a cutover day
 *    that somehow has content but no cards)
 */
export function resolveDayMode(bundle: JournalDayBundle): DayMode {
  const { journal, cards } = bundle;
  if ((cards.editable || cards.page_kept) && cards.cards.length > 0) return 'cards';
  if (cards.editable && cards.cards.length === 0 && !journal.content.trim()) return 'empty';
  return 'blob';
}

/** One piece of a search hit's excerpt — `hit` pieces are the words that
 * matched, bolded by the search sheet (cardsearch.py _split_snippet). */
export interface SearchSnippetPiece {
  text: string;
  hit: boolean;
}

/** One card the journal search found (GET /api/journal/search). */
export interface SearchHit {
  id: string;
  day: string;
  ts: string | null;
  /** How far to trust `ts`'s time of day (cardClock.ts). Absent = exact. */
  clock?: CardClock;
  who: CardWho;
  kind: string | null;
  tags: string[];
  snippet: SearchSnippetPiece[];
  /** The card's whole text with each matching word wrapped in the
   * searchMarks.ts markers — what the results pane renders. */
  marked_body: string;
}

export interface SearchResponse {
  q: string;
  total: number;
  hits: SearchHit[];
}

export type SearchWho = '' | CardWho;

/** What the journal is searching for — mirrors the /journal URL's q/who/from/to. */
export interface SearchFilters {
  q: string;
  who: SearchWho;
  from: string;
  to: string;
}
