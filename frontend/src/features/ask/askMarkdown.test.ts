import { describe, expect, it } from 'vitest';
import { parseMarkdown, type Block } from './askMarkdown';

// A reply the way Claude writes one: a heading, a nested numbered list, a
// table, a code block and a link — read whole, and again half-written.
const REPLY = [
  '## How to brew',
  '',
  '1. Heat the water',
  '   - not boiling',
  '   - about 90°C',
  '2. Steep for **3 minutes**',
  '',
  '| Tea | Time |',
  '|:----|-----:|',
  '| Green | 2 min |',
  '',
  '```python',
  'print("<b>hi</b>")',
  '```',
  '',
  'More at [the guide](https://example.org/tea) or javascript:alert(1).',
].join('\n');

const kinds = (blocks: Block[]) => blocks.map((block) => block.kind);

describe('askMarkdown', () => {
  it('reads a whole reply into its blocks, nested lists nested', () => {
    const blocks = parseMarkdown(REPLY);
    expect(kinds(blocks)).toEqual(['heading', 'list', 'table', 'code', 'paragraph']);
    const list = blocks[1] as Extract<Block, { kind: 'list' }>;
    expect(list.ordered && list.items.length).toBe(2);
    expect(kinds(list.items[0])).toEqual(['paragraph', 'list']);
    const table = blocks[2] as Extract<Block, { kind: 'table' }>;
    expect(table.align).toEqual(['left', 'right']);
    const code = blocks[3] as Extract<Block, { kind: 'code' }>;
    expect([code.lang, code.text, code.open]).toEqual(['python', 'print("<b>hi</b>")', false]);
    const links = JSON.stringify(blocks[4]);
    expect(links).toContain('"href":"https://example.org/tea"');
    expect(links).not.toContain('"href":"javascript');
  });

  it('draws a half-written reply without losing what is there', () => {
    const cut = REPLY.slice(0, REPLY.indexOf('```python') + 'print("<b>'.length + 10);
    const blocks = parseMarkdown(cut);
    const code = blocks[blocks.length - 1] as Extract<Block, { kind: 'code' }>;
    expect(code.kind === 'code' && code.open).toBe(true);
    expect(code.text.startsWith('print(')).toBe(true);
  });
});
