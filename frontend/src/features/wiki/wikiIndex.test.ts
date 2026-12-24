import { describe, expect, it } from 'vitest';
import { allThreads, peopleByLetter, type WikiIndex, type WikiPerson } from './wikiIndex';

const person = (name: string): WikiPerson => ({ slug: name.toLowerCase(), name, cards: 0, threads: [] });
const thread = (name: string, cards: number) => ({
  slug: name.toLowerCase(), name, status: 'active', cards, also: [], people: [],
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
    };
    expect(allThreads(index).map((each) => each.name)).toEqual(['Orphan', 'Long COVID', 'Migraines']);
  });
});
