/**
 * WikiArticle.tsx — the wiki's front page: the article about the owner.
 *
 * Laid out like an encyclopedia entry: a title, a small fact box, opening
 * paragraphs, a contents list, then sections. Under each section that names
 * fronts, a "Pages in this section" list shows those fronts' threads, nested
 * the way the threads sit under each other, each with a one-line teaser of
 * its newest summary. Every name is a link one level down.
 *
 * The words come from the owner's `wiki/me.md`; this file only draws them.
 *
 * Touches: wikiIndex.ts (shapes, nesting, teaser), WikiText.tsx (prose with
 * links), WikiThreadPage.tsx (where a thread link lands).
 */
import { Link } from '@tanstack/react-router';
import { WikiText } from './WikiText';
import {
  countLabel,
  nestThreads,
  teaser,
  type NestedThread,
  type WikiArticleData,
  type WikiIndex,
} from './wikiIndex';
import styles from './WikiIndexPage.module.css';

/** A heading -> the id its section is reached by from the contents list. */
function sectionId(heading: string): string {
  return `wiki-${heading.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
}

export function WikiArticle({ index, article }: { index: WikiIndex; article: WikiArticleData }) {
  const threadCount = index.fronts.reduce((total, front) => total + front.threads.length, 0);
  return (
    <article className={styles.article}>
      <h2 className={styles.articleTitle}>{article.title || 'Wiki'}</h2>

      {/* The fact box: the journal's own numbers, counted fresh each time. */}
      <dl className={styles.factBox}>
        <div>
          <dt>Journal since</dt>
          <dd>{index.since || '—'}</dd>
        </div>
        <div>
          <dt>Cards</dt>
          <dd>{index.cards.toLocaleString()}</dd>
        </div>
        <div>
          <dt>Threads</dt>
          <dd>{threadCount}</dd>
        </div>
        <div>
          <dt>People</dt>
          <dd>{index.people.length}</dd>
        </div>
      </dl>

      {article.lead.map((paragraph, position) => (
        <WikiText key={position} text={paragraph} links={article.links} />
      ))}

      {article.sections.length ? (
        <nav className={styles.contents} aria-label="Contents">
          <div className={styles.contentsTitle}>Contents</div>
          <ol>
            {article.sections.map((section) => (
              <li key={section.heading}>
                <a className={styles.contentsLink} href={`#${sectionId(section.heading)}`}>
                  {section.heading}
                </a>
              </li>
            ))}
          </ol>
        </nav>
      ) : null}

      {article.sections.map((section) => {
        const threads = index.fronts
          .filter((front) => section.fronts.includes(front.id))
          .flatMap((front) => front.threads);
        return (
          <section key={section.heading} id={sectionId(section.heading)}>
            <h3 className={styles.sectionTitle}>{section.heading}</h3>
            {section.paragraphs.map((paragraph, position) => (
              <WikiText key={position} text={paragraph} links={article.links} />
            ))}
            {threads.length ? (
              <div className={styles.subPages}>
                <div className={styles.subPagesTitle}>Pages in this section</div>
                <NestedList nested={nestThreads(threads)} />
              </div>
            ) : null}
          </section>
        );
      })}

      {article.updated ? (
        <p className={styles.updated}>
          Article last written {article.updated}
          {article.checked && article.checked > article.updated ? `, last checked ${article.checked}` : ''}.
        </p>
      ) : null}
    </article>
  );
}

/** Threads as an indented list: each thread, then the threads under it. */
export function NestedList({ nested }: { nested: NestedThread[] }) {
  return (
    <ul className={styles.nested}>
      {nested.map(({ thread, children }) => (
        <li key={thread.slug}>
          <Link className={styles.nestedLink} to="/wiki/$slug" params={{ slug: thread.slug }}>
            {thread.name}
          </Link>
          <span className={styles.nestedMeta}>
            {countLabel(thread.cards, 'card')}
            {thread.status && thread.status !== 'active' ? ` · ${thread.status}` : ''}
          </span>
          {thread.summary ? <div className={styles.teaser}>{teaser(thread.summary)}</div> : null}
          {children.length ? <NestedList nested={children} /> : null}
        </li>
      ))}
    </ul>
  );
}
