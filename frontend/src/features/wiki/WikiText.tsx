/**
 * WikiText.tsx — one paragraph of the wiki article, drawn with its links.
 *
 * The article's prose arrives as plain text with three marks in it
 * (`[[slug]]` links, `**bold**`, `*italic*`). wikiIndex.ts cuts it into
 * pieces; this turns each piece into the right element. A thread link goes to
 * that thread's wiki page, a person link to their person page.
 *
 * Touches: wikiIndex.ts (tokenize), WikiArticle.tsx (the caller).
 */
import { Link } from '@tanstack/react-router';
import { tokenize, type WikiArticleData } from './wikiIndex';
import styles from './WikiIndexPage.module.css';

export function WikiText({ text, links }: { text: string; links: WikiArticleData['links'] }) {
  return (
    <p className={styles.prose}>
      {tokenize(text, links).map((token, position) => {
        if (token.kind === 'thread') {
          return (
            <Link key={position} className={styles.inlineLink} to="/wiki/$slug" params={{ slug: token.slug }}>
              {token.text}
            </Link>
          );
        }
        if (token.kind === 'person') {
          return (
            <Link key={position} className={styles.inlineLink} to="/person/$slug" params={{ slug: token.slug }}>
              {token.text}
            </Link>
          );
        }
        if (token.kind === 'bold') return <strong key={position}>{token.text}</strong>;
        if (token.kind === 'italic') return <em key={position}>{token.text}</em>;
        return <span key={position}>{token.text}</span>;
      })}
    </p>
  );
}
