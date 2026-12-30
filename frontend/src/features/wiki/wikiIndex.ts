/**
 * wikiIndex.ts — the data behind the Wiki pages: its shapes, its one server
 * call, and the small pure helpers that search, group and nest it.
 *
 * The wiki opens on one written article about the owner, the way an
 * encyclopedia opens on its subject, and links down into the journal's two
 * kinds of page: threads and people. The server (routes/wiki_index.py,
 * GET /api/wiki/index) hands back that article, every thread grouped under
 * its main front (with its newest summary, its parent threads and the people
 * who appear in it), and every person A to Z. Nothing here writes anything.
 *
 * Touches: routes/wiki_index.py (the feed); WikiIndexPage.tsx,
 * WikiArticle.tsx and WikiThreadPage.tsx (the readers).
 */
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';

/** A person listed under a thread, or a thread listed under a person. */
export interface WikiLink {
  slug: string;
  name: string;
  /** Journal cards that wear both labels. */
  cards: number;
}

export interface WikiThread {
  slug: string;
  name: string;
  /** '', 'active', 'dormant' or 'retired' — the thread file's own word. */
  status: string;
  cards: number;
  /** The thread's other fronts, after the one it is filed under. */
  also: string[];
  people: WikiLink[];
  /** The threads this one sits under (its file's `parents:`), by slug. */
  parents: string[];
  /** The newest summary written of the thread; '' when there is none yet. */
  summary: string;
}

export interface WikiFront {
  /** '' is the group for threads with no front in the vocabulary. */
  id: string;
  name: string;
  cards: number;
  threads: WikiThread[];
}

export interface WikiPerson {
  slug: string;
  name: string;
  cards: number;
  threads: WikiLink[];
}

/** One `## Heading` of the front-page article. */
export interface WikiSection {
  heading: string;
  /** The fronts whose threads are listed under this section. */
  fronts: string[];
  paragraphs: string[];
}

/** The front-page article, read from the owner's `wiki/me.md`. */
export interface WikiArticleData {
  title: string;
  /** The day the article's words last changed (YYYY-MM-DD), or ''. */
  updated: string;
  /** The day it was last looked over for out-of-date facts, or '' / absent. */
  checked?: string;
  lead: string[];
  sections: WikiSection[];
  /** What each `[[slug]]` in the prose points at; a slug not here is no link. */
  links: Record<string, { kind: 'thread' | 'person'; name: string }>;
}

export interface WikiIndex {
  /** null when no article has been written yet. */
  article: WikiArticleData | null;
  fronts: WikiFront[];
  people: WikiPerson[];
  /** Live journal cards, and the day of the first one (YYYY-MM-DD). */
  cards: number;
  since: string;
}

export const WIKI_INDEX_KEY = ['wiki', 'index'] as const;

/** The whole index in one read. It changes slowly, so no polling. */
export function useWikiIndex() {
  return useQuery({
    queryKey: WIKI_INDEX_KEY,
    queryFn: ({ signal }) => api.get<WikiIndex>('/api/wiki/index', signal),
    staleTime: 5 * 60 * 1000,
  });
}

/** Does this name contain what she typed? Case doesn't matter. */
export function nameMatches(name: string, search: string): boolean {
  return name.toLowerCase().includes(search.trim().toLowerCase());
}

/** Every thread on the page as one flat list, most cards first. */
export function allThreads(index: WikiIndex): WikiThread[] {
  return index.fronts
    .flatMap((front) => front.threads)
    .sort((first, second) => second.cards - first.cards || first.name.localeCompare(second.name));
}

/**
 * Group people under the first letter of their name, A to Z. A name that
 * doesn't start with a letter goes under '#', last.
 */
export function peopleByLetter(people: WikiPerson[]): Array<{ letter: string; people: WikiPerson[] }> {
  const groups = new Map<string, WikiPerson[]>();
  for (const person of people) {
    const first = person.name.trim().charAt(0).toUpperCase();
    const letter = /[A-Z]/.test(first) ? first : '#';
    groups.set(letter, [...(groups.get(letter) ?? []), person]);
  }
  return [...groups.entries()]
    .sort(([first], [second]) => {
      if (first === '#') return 1;
      if (second === '#') return -1;
      return first.localeCompare(second);
    })
    .map(([letter, grouped]) => ({ letter, people: grouped }));
}

/** "1 card" / "12 cards" — the count the way the page words it. */
export function countLabel(count: number, noun: string): string {
  return `${count.toLocaleString()} ${noun}${count === 1 ? '' : 's'}`;
}

/** One piece of a paragraph: plain words, emphasis, or a link to a page. */
export type WikiToken =
  | { kind: 'text' | 'bold' | 'italic'; text: string }
  | { kind: 'thread' | 'person'; text: string; slug: string };

const INLINE_MARK = /\[\[([^\]|]+)(?:\|([^\]]*))?\]\]|\*\*([^*]+)\*\*|\*([^*]+)\*/g;

/**
 * Cut a paragraph of the article into pieces the page can draw.
 *
 * Three marks are understood: `[[slug]]` or `[[slug|words]]` (a link),
 * `**bold**` and `*italic*`. A link shows the words given, or else the page's
 * own name. A `[[slug]]` that points at no known page comes back as plain
 * text, so the article never shows a link that goes nowhere.
 */
export function tokenize(text: string, links: WikiArticleData['links']): WikiToken[] {
  const tokens: WikiToken[] = [];
  let position = 0;
  for (const match of text.matchAll(INLINE_MARK)) {
    const start = match.index ?? 0;
    if (start > position) tokens.push({ kind: 'text', text: text.slice(position, start) });
    const [, linkSlug, linkWords, bold, italic] = match;
    if (linkSlug !== undefined) {
      const slug = linkSlug.trim().toLowerCase();
      const target = links[slug];
      const words = linkWords?.trim() || target?.name || linkSlug.trim();
      tokens.push(target ? { kind: target.kind, text: words, slug } : { kind: 'text', text: words });
    } else if (bold !== undefined) {
      tokens.push({ kind: 'bold', text: bold });
    } else {
      tokens.push({ kind: 'italic', text: italic });
    }
    position = start + match[0].length;
  }
  if (position < text.length) tokens.push({ kind: 'text', text: text.slice(position) });
  return tokens;
}

/** A thread with the threads nested under it. */
export interface NestedThread {
  thread: WikiThread;
  children: NestedThread[];
}

/**
 * Nest a set of threads the way their files say they sit under each other.
 *
 * A thread goes under its first parent that is in the same set; a thread with
 * no parent in the set stays at the top. Every thread comes back exactly once:
 * if two threads name each other as parent (a loop), neither would have a way
 * down from the top, so whatever is left unplaced is put at the top too.
 */
export function nestThreads(threads: WikiThread[]): NestedThread[] {
  const inSet = new Set(threads.map((thread) => thread.slug));
  const childrenOf = new Map<string, WikiThread[]>();
  const tops: WikiThread[] = [];
  for (const thread of threads) {
    const parent = thread.parents.find((slug) => inSet.has(slug) && slug !== thread.slug);
    if (parent) childrenOf.set(parent, [...(childrenOf.get(parent) ?? []), thread]);
    else tops.push(thread);
  }
  const placed = new Set<string>();
  const build = (thread: WikiThread): NestedThread => {
    placed.add(thread.slug);
    const children = (childrenOf.get(thread.slug) ?? []).filter((child) => !placed.has(child.slug));
    return { thread, children: children.map(build) };
  };
  const nested = tops.map(build);
  for (const thread of threads) if (!placed.has(thread.slug)) nested.push(build(thread));
  return nested;
}

/** The first sentence or so of a summary, for a one-line teaser. */
export function teaser(summary: string, limit = 150): string {
  const text = summary.trim();
  if (text.length <= limit) return text;
  const cut = text.slice(0, limit);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(' '), 0)) || cut}…`;
}
