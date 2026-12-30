import { describe, expect, it } from 'vitest';
import {
  allThreads,
  nestThreads,
  peopleByLetter,
  tokenize,
  type NestedThread,
  type WikiIndex,
  type WikiPerson,
} from './wikiIndex';

const person = (name: string): WikiPerson => ({ slug: name.toLowerCase(), name, cards: 0, threads: [] });
const thread = (name: string, cards: number, parents: string[] = []) => ({
  slug: name.toLowerCase(), name, status: 'active', cards, also: [], people: [], parents, summary: '',
});

describe('the wiki index helpers', () => {
  it('groups people A to Z by first letter, with non-letter names last', () => {
    const groups = peopleByLetter([person('3jane'), person('bill'), person('Autumn'), person('Briana')]);
    expect(groups.map((group) => [group.letter, group.people.map((each) => each.name)])).toEqual([
      ['A', ['Autumn']],
      ['B', ['bill', 'Briana']],
      ['#', ['3jane']],
    ]);
  });

  it('flattens every front into one list for search, most cards first, losing none', () => {
    const index: WikiIndex = {
      fronts: [
        { id: 'health', name: 'Health', cards: 6, threads: [thread('Migraines', 1), thread('Long COVID', 5)] },
        { id: '', name: 'No front', cards: 9, threads: [thread('Orphan', 9)] },
      ],
      people: [],
      article: null,
      cards: 0,
      since: '',
    };
    expect(allThreads(index).map((each) => each.name)).toEqual(['Orphan', 'Long COVID', 'Migraines']);
  });

  it('turns article prose into links, emphasis and plain words, and never links to a missing page', () => {
    const links = {
      worries: { kind: 'thread' as const, name: 'Worries' },
      ezra: { kind: 'person' as const, name: 'Ezra' },
    };
    expect(tokenize('**She** names [[worries]], [[Ezra|her ex]] and [[ghost]] in *Amen*.', links)).toEqual([
      { kind: 'bold', text: 'She' },
      { kind: 'text', text: ' names ' },
      { kind: 'thread', text: 'Worries', slug: 'worries' },
      { kind: 'text', text: ', ' },
      { kind: 'person', text: 'her ex', slug: 'ezra' },
      { kind: 'text', text: ' and ' },
      { kind: 'text', text: 'ghost' },
      { kind: 'text', text: ' in ' },
      { kind: 'italic', text: 'Amen' },
      { kind: 'text', text: '.' },
    ]);
  });

  it('nests threads under their parents and returns each one exactly once, even in a loop', () => {
    const outline = (nested: NestedThread[]): unknown[] =>
      nested.map(({ thread: each, children }) => [each.slug, outline(children)]);
    const flat = (nested: NestedThread[]): string[] =>
      nested.flatMap(({ thread: each, children }) => [each.slug, ...flat(children)]);

    const family = [
      thread('worries', 9),
      thread('engine', 5, ['worries']),
      thread('jobfear', 3, ['engine', 'elsewhere']),
      thread('alone', 1, ['elsewhere']),
    ];
    expect(outline(nestThreads(family))).toEqual([
      ['worries', [['engine', [['jobfear', []]]]]],
      ['alone', []],
    ]);

    const loop = [thread('a', 1, ['b']), thread('b', 1, ['a']), thread('c', 1)];
    expect(flat(nestThreads(loop)).sort()).toEqual(['a', 'b', 'c']);
  });
});
