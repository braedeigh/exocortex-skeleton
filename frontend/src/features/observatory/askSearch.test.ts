import { describe, expect, it } from 'vitest';
import { askSearch } from './askSearch';

describe('askSearch', () => {
  it('keeps a session id and drops anything that is not one', () => {
    expect(askSearch({ conv: '2026-12-30.163749' })).toEqual({ conv: '2026-12-30.163749' });
    for (const bad of ['', '../etc', 'a b', '<script>', 42, undefined]) {
      expect(askSearch({ conv: bad })).toEqual({});
    }
  });
});
