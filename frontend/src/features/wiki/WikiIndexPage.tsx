/**
 * WikiIndexPage.tsx — the Wiki page (/wiki), laid out like an encyclopedia.
 *
 * It opens on the Article: a written summary of the owner whose sections link
 * down into the journal's pages (WikiArticle.tsx). Two more views list every
 * page there is, the way a wiki's "all pages" does:
 *   - Threads — one collapsible card per life front; inside it, each thread
 *     filed under that front, with the people who appear in it.
 *   - People — everyone A to Z, each with the threads they appear in.
 * A search box narrows the two lists by name. A thread's name leads to its
 * wiki page (WikiThreadPage.tsx), a person's to their person page; nothing
 * here edits anything.
 *
 * Touches: wikiIndex.ts (the data and helpers), routes/wiki_index.py (the
 * feed), WikiArticle.tsx, WikiThreadPage.tsx (/wiki/$slug), the person page
 * (/person/$slug), CollapsibleCard (the shared open/closed card).
 *
 * Prompts: "help me decide on a wiki style organization of all of the things
 * in [the journal]" → "Build a small index page in the app" → "I want it to
 * be like Wikipedia. A summary of me, and then links to other pages ... All
 * nested like Wikipedia would be."
 */
import { useState } from 'react';
import { Link } from '@tanstack/react-router';
import { CollapsibleCard } from '../body/CollapsibleCard';
import { FRONT_EMOJI } from '../fronts/useFronts';
import { WikiArticle } from './WikiArticle';
import {
  allThreads,
  countLabel,
  nameMatches,
  peopleByLetter,
  useWikiIndex,
  type WikiFront,
  type WikiLink,
  type WikiPerson,
  type WikiThread,
} from './wikiIndex';
import styles from './WikiIndexPage.module.css';

type ViewKind = 'article' | 'threads' | 'people';

const VIEW_LABEL: Record<ViewKind, string> = { article: 'Article', threads: 'Threads', people: 'People' };

/** How many linked names a row shows before the "+N more" button. */
const LINKS_SHOWN = 5;

export function WikiIndexPage() {
  const [kind, setKind] = useState<ViewKind>('article');
  const [search, setSearch] = useState('');
  const { data, isLoading, isError } = useWikiIndex();

  const threads = data ? allThreads(data) : [];
  const people = data?.people ?? [];
  const searching = search.trim().length > 0;
  const frontNames = new Map((data?.fronts ?? []).map((front) => [front.id, front.name]));

  return (
    <div className={styles.page}>
      <div className={styles.kindRow}>
        {(['article', 'threads', 'people'] as const).map((option) => (
          <button
            key={option}
            type="button"
            className={kind === option ? `${styles.chip} ${styles.chipActive}` : styles.chip}
            aria-pressed={kind === option}
            onClick={() => setKind(option)}
          >
            {VIEW_LABEL[option]}
          </button>
        ))}
      </div>

      {kind !== 'article' ? (
        <>
          <p className={styles.lede}>
            Every page in the journal: {countLabel(threads.length, 'thread')} and{' '}
            {countLabel(people.length, 'person').replace('persons', 'people')}.
          </p>
          <input
            className={styles.search}
            type="search"
            placeholder="Find a thread or a person"
            aria-label="Find a thread or a person"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </>
      ) : null}

      {isLoading ? (
        <div className={styles.empty}>Loading&hellip;</div>
      ) : isError || !data ? (
        <div className={styles.empty}>Sign in to see the index.</div>
      ) : kind === 'article' ? (
        data.article ? (
          <WikiArticle index={data} article={data.article} />
        ) : (
          <div className={styles.empty}>
            No article has been written yet. The Threads and People lists above hold every page.
          </div>
        )
      ) : kind === 'threads' ? (
        searching ? (
          // While she is searching, the fronts step aside: matching threads
          // come back as one flat list so nothing hides in a closed card.
          <ThreadList
            threads={threads.filter((thread) => nameMatches(thread.name, search))}
            frontNames={frontNames}
          />
        ) : (
          data.fronts.map((front) => <FrontCard key={front.id} front={front} frontNames={frontNames} />)
        )
      ) : (
        <PeopleList people={people.filter((person) => nameMatches(person.name, search))} />
      )}
    </div>
  );
}

/** One front as a collapsible card holding its threads. */
function FrontCard({ front, frontNames }: { front: WikiFront; frontNames: Map<string, string> }) {
  const emoji = FRONT_EMOJI[front.id] ?? '🏷️';
  return (
    <CollapsibleCard
      cardKey={`wiki-front-${front.id || 'none'}`}
      title={`${emoji} ${front.name}`}
      note={
        front.threads.length
          ? `${countLabel(front.threads.length, 'thread')} · ${countLabel(front.cards, 'card')}`
          : 'no threads'
      }
    >
      <ThreadList threads={front.threads} frontNames={frontNames} />
    </CollapsibleCard>
  );
}

function ThreadList({ threads, frontNames }: { threads: WikiThread[]; frontNames: Map<string, string> }) {
  if (!threads.length) return <div className={styles.empty}>No threads here.</div>;
  return (
    <ul className={styles.rows}>
      {threads.map((thread) => (
        <li key={thread.slug} className={styles.row}>
          <div className={styles.rowHead}>
            <Link className={styles.rowName} to="/wiki/$slug" params={{ slug: thread.slug }}>
              {thread.name}
            </Link>
            {thread.status && thread.status !== 'active' ? (
              <span className={styles.status}>{thread.status}</span>
            ) : null}
            <span className={styles.count}>{countLabel(thread.cards, 'card')}</span>
          </div>
          {thread.also.length ? (
            <div className={styles.also}>
              also under {thread.also.map((frontId) => frontNames.get(frontId) ?? frontId).join(', ')}
            </div>
          ) : null}
          <LinkLine links={thread.people} to="person" />
        </li>
      ))}
    </ul>
  );
}

function PeopleList({ people }: { people: WikiPerson[] }) {
  if (!people.length) return <div className={styles.empty}>No one by that name.</div>;
  return (
    <>
      {peopleByLetter(people).map((group) => (
        <section key={group.letter}>
          <h3 className={styles.letter}>{group.letter}</h3>
          <ul className={styles.rows}>
            {group.people.map((person) => (
              <li key={person.slug} className={styles.row}>
                <div className={styles.rowHead}>
                  <Link className={styles.rowName} to="/person/$slug" params={{ slug: person.slug }}>
                    {person.name}
                  </Link>
                  <span className={styles.count}>{countLabel(person.cards, 'card')}</span>
                </div>
                <LinkLine links={person.threads} to="thread" />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

/**
 * The line of linked names under a row — the people in a thread, or the
 * threads a person is in. Shows the first few (most shared cards first) and
 * a "+N more" button that opens the rest.
 */
function LinkLine({ links, to }: { links: WikiLink[]; to: 'person' | 'thread' }) {
  const [showAll, setShowAll] = useState(false);
  if (!links.length) return null;
  const shown = showAll ? links : links.slice(0, LINKS_SHOWN);
  const hidden = links.length - shown.length;
  return (
    <div className={styles.links}>
      {shown.map((link) =>
        to === 'person' ? (
          <Link key={link.slug} className={styles.link} to="/person/$slug" params={{ slug: link.slug }}>
            {link.name}
          </Link>
        ) : (
          <Link key={link.slug} className={styles.link} to="/wiki/$slug" params={{ slug: link.slug }}>
            {link.name}
          </Link>
        ),
      )}
      {hidden > 0 ? (
        <button type="button" className={styles.more} onClick={() => setShowAll(true)}>
          +{hidden} more
        </button>
      ) : null}
    </div>
  );
}
