/**
 * wikiIndex.ts — the data behind the Wiki page: its shapes, its one server
 * call, and the small pure helpers that search and group it.
 *
 * The journal has two kinds of page, a thread and a person. The server
 * (routes/wiki_index.py, GET /api/wiki/index) hands back every thread grouped
 * under its main front, with the people who appear in it, and every person
 * A to Z with the threads they appear in. Nothing here writes anything.
 *
 * Touches: routes/wiki_index.py (the feed), WikiIndexPage.tsx (the reader).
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

export interface WikiIndex {
  fronts: WikiFront[];
  people: WikiPerson[];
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
