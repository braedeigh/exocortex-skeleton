/**
 * askMarkdown.ts — reads a reply's Markdown into blocks the Ask page can draw.
 *
 * Plain English: Claude answers in Markdown — headings, lists (numbered,
 * bulleted, nested), tables, fenced code blocks, quotes, links. The app's
 * shared renderer (features/journal/markdown.ts) only knows the small slice
 * the journal writes, so Ask has its own. This file only READS: it turns the
 * text into a tree of blocks and inline pieces, and AskMarkdown.tsx draws
 * them as React elements — never as an HTML string, so nothing in a reply
 * can inject markup.
 *
 * It is forgiving on purpose, because it is also run on a reply that is still
 * being written: a code fence that hasn't closed yet is a code block to the
 * end, and a half-typed table row is just text until its divider arrives.
 */

export type Inline =
  | { kind: 'text'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'strong' | 'em' | 'del'; children: Inline[] }
  | { kind: 'link'; href: string; children: Inline[] }
  | { kind: 'break' };

export type Align = 'left' | 'center' | 'right' | null;

export type Block =
  | { kind: 'heading'; level: number; children: Inline[] }
  | { kind: 'paragraph'; children: Inline[] }
  | { kind: 'code'; lang: string; text: string; open: boolean }
  | { kind: 'list'; ordered: boolean; start: number; items: Block[][]; tight: boolean }
  | { kind: 'quote'; children: Block[] }
  | { kind: 'table'; head: Inline[][]; align: Align[]; rows: Inline[][][] }
  | { kind: 'rule' };

// --- Lines that start a block ---------------------------------------------------

const FENCE = /^(\s{0,3})(`{3,}|~{3,})\s*([\w+#.-]*)/;
const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const QUOTE = /^\s{0,3}>\s?/;
const LIST_ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const TABLE_DIVIDER = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

function indentOf(line: string): number {
  const match = /^\s*/.exec(line);
  return match ? match[0].replace(/\t/g, '    ').length : 0;
}

function isTableStart(lines: string[], index: number): boolean {
  return lines[index].includes('|') && index + 1 < lines.length && TABLE_DIVIDER.test(lines[index + 1]) && lines[index + 1].includes('-');
}

function startsBlock(lines: string[], index: number): boolean {
  const line = lines[index];
  return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || LIST_ITEM.test(line) || isTableStart(lines, index);
}

// Split one table row into its cells: outer pipes dropped, an escaped "\|"
// kept as a literal pipe inside its cell.
function tableCells(line: string): string[] {
  const marker = '\u0002';
  const inner = line.trim().split('\\|').join(marker).replace(/^\|/, '').replace(/\|$/, '');
  return inner.split('|').map((cell) => cell.trim().split(marker).join('|'));
}

function cellAlign(divider: string): Align {
  const cell = divider.trim();
  if (cell.startsWith(':') && cell.endsWith(':')) return 'center';
  if (cell.endsWith(':')) return 'right';
  if (cell.startsWith(':')) return 'left';
  return null;
}

// --- Blocks ------------------------------------------------------------------------

/** Read Markdown text into blocks. */
export function parseMarkdown(text: string): Block[] {
  return parseLines(text.replace(/\r\n?/g, '\n').split('\n'));
}

function parseLines(lines: string[]): Block[] {
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    // A fenced code block runs to its closing fence — or to the end, while
    // the reply is still being written.
    const fence = FENCE.exec(line);
    if (fence) {
      const marker = fence[2];
      const body: string[] = [];
      i += 1;
      let closed = false;
      while (i < lines.length) {
        if (lines[i].trim().startsWith(marker[0].repeat(marker.length)) && !lines[i].trim().slice(marker.length).trim()) {
          closed = true;
          i += 1;
          break;
        }
        body.push(lines[i].slice(Math.min(fence[1].length, indentOf(lines[i]))));
        i += 1;
      }
      blocks.push({ kind: 'code', lang: fence[3] || '', text: body.join('\n'), open: !closed });
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ kind: 'heading', level: heading[1].length, children: parseInline(heading[2]) });
      i += 1;
      continue;
    }

    if (RULE.test(line)) {
      blocks.push({ kind: 'rule' });
      i += 1;
      continue;
    }

    // A quote: its lines with the ">" taken off, read as blocks of their own.
    if (QUOTE.test(line)) {
      const inner: string[] = [];
      while (i < lines.length && lines[i].trim() && (QUOTE.test(lines[i]) || !startsBlock(lines, i))) {
        inner.push(lines[i].replace(QUOTE, ''));
        i += 1;
      }
      blocks.push({ kind: 'quote', children: parseLines(inner) });
      continue;
    }

    if (isTableStart(lines, i)) {
      const head = tableCells(line);
      const align = tableCells(lines[i + 1]).map(cellAlign);
      i += 2;
      const rows: Inline[][][] = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        const cells = tableCells(lines[i]);
        rows.push(head.map((_cell, column) => parseInline(cells[column] ?? '')));
        i += 1;
      }
      blocks.push({ kind: 'table', head: head.map((cell) => parseInline(cell)), align, rows });
      continue;
    }

    const item = LIST_ITEM.exec(line);
    if (item) {
      const parsed = parseList(lines, i);
      blocks.push(parsed.block);
      i = parsed.next;
      continue;
    }

    // A paragraph runs until a blank line or the start of another block. Its
    // single line breaks are kept as breaks: chat replies mean them.
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && (para.length === 0 || !startsBlock(lines, i))) {
      para.push(lines[i].trim());
      i += 1;
    }
    const children: Inline[] = [];
    para.forEach((part, index) => {
      if (index > 0) children.push({ kind: 'break' });
      children.push(...parseInline(part));
    });
    blocks.push({ kind: 'paragraph', children });
  }
  return blocks;
}

/**
 * A list, starting at line `start`: every item at the first item's indent,
 * each item's own lines (indented under it, or carried straight on) read as
 * blocks of their own — which is how a nested list comes out nested.
 */
function parseList(lines: string[], start: number): { block: Block; next: number } {
  const first = LIST_ITEM.exec(lines[start]);
  const baseIndent = first ? first[1].length : 0;
  const ordered = Boolean(first && /\d/.test(first[2]));
  const items: string[][] = [];
  let tight = true;
  let i = start;
  while (i < lines.length) {
    const line = lines[i];
    const match = LIST_ITEM.exec(line);
    if (match && match[1].length <= baseIndent + 1 && /\d/.test(match[2]) === ordered) {
      items.push([match[3]]);
      i += 1;
      continue;
    }
    if (!items.length) break;
    if (!line.trim()) {
      // A blank line: the list goes on only if what follows is indented under
      // an item or is the next item.
      let next = i + 1;
      while (next < lines.length && !lines[next].trim()) next += 1;
      if (next >= lines.length) break;
      const nextItem = LIST_ITEM.exec(lines[next]);
      const continues = indentOf(lines[next]) > baseIndent || (nextItem && nextItem[1].length <= baseIndent + 1 && /\d/.test(nextItem[2]) === ordered);
      if (!continues) break;
      tight = false;
      items[items.length - 1].push('');
      i += 1;
      continue;
    }
    if (indentOf(line) > baseIndent) {
      items[items.length - 1].push(line.slice(Math.min(indentOf(line), baseIndent + 2)));
      i += 1;
      continue;
    }
    // A plain line straight after an item carries on its text (a "lazy" line).
    if (!startsBlock(lines, i)) {
      items[items.length - 1].push(line);
      i += 1;
      continue;
    }
    break;
  }
  const startNumber = first && ordered ? parseInt(first[2], 10) : 1;
  return {
    block: { kind: 'list', ordered, start: startNumber, items: items.map((item) => parseLines(item)), tight },
    next: i,
  };
}

// --- Inline pieces ------------------------------------------------------------------
// One pass over the text, looking for the earliest of: `code`, **strong**,
// *em*, ~~struck~~, [a link](url), or a bare web address. Whatever comes
// before it is plain text; what's inside strong/em/struck/link is read again.

const INLINE = new RegExp(
  [
    '(`+)([^`][\\s\\S]*?)\\1', // 1,2 code
    '\\*\\*(?=\\S)([\\s\\S]*?\\S)\\*\\*', // 3 strong
    '__(?=\\S)([\\s\\S]*?\\S)__', // 4 strong
    '\\*(?=[^\\s*])([\\s\\S]*?[^\\s*])\\*', // 5 em
    '~~(?=\\S)([\\s\\S]*?\\S)~~', // 6 struck
    '\\[([^\\]]+)\\]\\(\\s*<?([^)\\s>]+)>?(?:\\s+"[^"]*")?\\s*\\)', // 7,8 link
    '<(https?://[^>\\s]+)>', // 9 bracketed address
    '(https?://[^\\s<>()\\[\\]]*[^\\s<>()\\[\\].,;:!?\'"*_])', // 10 bare address
  ].join('|'),
);

/** Only web and mail links are followed; anything else is shown as text. */
export function safeHref(href: string): string | null {
  const trimmed = href.trim();
  return /^(https?:|mailto:)/i.test(trimmed) ? trimmed : null;
}

export function parseInline(text: string): Inline[] {
  const out: Inline[] = [];
  let rest = text;
  while (rest) {
    const match = INLINE.exec(rest);
    if (!match) {
      out.push({ kind: 'text', text: rest });
      break;
    }
    if (match.index > 0) out.push({ kind: 'text', text: rest.slice(0, match.index) });
    if (match[2] !== undefined) {
      out.push({ kind: 'code', text: match[2].replace(/^ (.*) $/, '$1') });
    } else if (match[3] !== undefined || match[4] !== undefined) {
      out.push({ kind: 'strong', children: parseInline(match[3] ?? match[4]) });
    } else if (match[5] !== undefined) {
      out.push({ kind: 'em', children: parseInline(match[5]) });
    } else if (match[6] !== undefined) {
      out.push({ kind: 'del', children: parseInline(match[6]) });
    } else if (match[7] !== undefined) {
      const href = safeHref(match[8]);
      out.push(href ? { kind: 'link', href, children: parseInline(match[7]) } : { kind: 'text', text: match[0] });
    } else {
      const address = match[9] ?? match[10];
      out.push({ kind: 'link', href: address, children: [{ kind: 'text', text: address }] });
    }
    rest = rest.slice(match.index + match[0].length);
  }
  return out;
}
