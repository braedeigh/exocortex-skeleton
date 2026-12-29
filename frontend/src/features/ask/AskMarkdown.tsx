import { memo, useMemo, useState, type ReactNode } from 'react';
import { parseMarkdown, type Block, type Inline } from './askMarkdown';
import { copyText } from './copy';
import { CheckIcon, CopyIcon } from './icons';
import styles from './AskPage.module.css';

/**
 * AskMarkdown.tsx — draws a reply's Markdown (read by askMarkdown.ts) as
 * React elements: headings, lists, tables with thin rules, quotes, and code
 * blocks on a slightly darker card with a copy button. Links open in a new
 * tab. Nothing is drawn from an HTML string.
 */

function renderInline(pieces: Inline[], key = ''): ReactNode[] {
  return pieces.map((piece, index) => {
    const k = `${key}${index}`;
    switch (piece.kind) {
      case 'text':
        return piece.text;
      case 'code':
        return (
          <code key={k} className={styles.inlineCode}>
            {piece.text}
          </code>
        );
      case 'strong':
        return <strong key={k}>{renderInline(piece.children, `${k}.`)}</strong>;
      case 'em':
        return <em key={k}>{renderInline(piece.children, `${k}.`)}</em>;
      case 'del':
        return <del key={k}>{renderInline(piece.children, `${k}.`)}</del>;
      case 'link':
        return (
          <a key={k} href={piece.href} target="_blank" rel="noopener noreferrer">
            {renderInline(piece.children, `${k}.`)}
          </a>
        );
      case 'break':
        return <br key={k} />;
    }
  });
}

/** A code block: the language and a copy button on a thin header, then the code. */
function CodeBlock({ lang, text }: { lang: string; text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await copyText(text)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  };
  return (
    <div className={styles.codeCard}>
      <div className={styles.codeHead}>
        <span>{lang || 'code'}</span>
        <button type="button" className={styles.codeCopy} onClick={copy} aria-label="Copy code">
          {copied ? <CheckIcon /> : <CopyIcon />}
          <span>{copied ? 'Copied' : 'Copy'}</span>
        </button>
      </div>
      <pre className={styles.codeBody}>
        <code>{text}</code>
      </pre>
    </div>
  );
}

function renderBlocks(blocks: Block[], tight = false, key = ''): ReactNode[] {
  return blocks.map((block, index) => {
    const k = `${key}${index}`;
    switch (block.kind) {
      case 'heading': {
        const level = Math.min(block.level + 1, 6);
        const Tag = `h${level}` as 'h2';
        return <Tag key={k}>{renderInline(block.children)}</Tag>;
      }
      case 'paragraph':
        // In a tight list an item's text sits on the line, not in a paragraph.
        return tight ? <span key={k}>{renderInline(block.children)}</span> : <p key={k}>{renderInline(block.children)}</p>;
      case 'code':
        return <CodeBlock key={k} lang={block.lang} text={block.text} />;
      case 'rule':
        return <hr key={k} />;
      case 'quote':
        return <blockquote key={k}>{renderBlocks(block.children, false, `${k}.`)}</blockquote>;
      case 'list': {
        const items = block.items.map((item, itemIndex) => (
          <li key={itemIndex}>{renderBlocks(item, block.tight, `${k}.${itemIndex}.`)}</li>
        ));
        return block.ordered ? (
          <ol key={k} start={block.start !== 1 ? block.start : undefined}>
            {items}
          </ol>
        ) : (
          <ul key={k}>{items}</ul>
        );
      }
      case 'table':
        return (
          <div key={k} className={styles.tableWrap}>
            <table>
              <thead>
                <tr>
                  {block.head.map((cell, column) => (
                    <th key={column} style={{ textAlign: block.align[column] ?? undefined }}>
                      {renderInline(cell)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {block.rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {row.map((cell, column) => (
                      <td key={column} style={{ textAlign: block.align[column] ?? undefined }}>
                        {renderInline(cell)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
    }
  });
}

export const AskMarkdown = memo(function AskMarkdown({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  return <div className={styles.prose}>{renderBlocks(blocks)}</div>;
});
