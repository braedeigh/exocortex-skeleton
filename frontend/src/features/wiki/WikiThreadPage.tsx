/**
 * WikiThreadPage.tsx — one thread as a wiki page (/wiki/$slug).
 *
 * The level under the front-page article. It says what the thread is (its
 * newest summary), where it sits (the front it is filed under and the threads
 * above it), and what is under it: the threads that name it as a parent, and
 * the people who appear in it. Each of those is a link, so she can keep
 * walking down or sideways. A button opens the full thread with every card.
 *
 * Read-only, and drawn entirely from the same one read as the rest of the
 * wiki (wikiIndex.ts).
 *
 * Touches: wikiIndex.ts (the data), WikiArticle.tsx (NestedList), the full
 * thread page (/threads/$slug) and person page (/person/$slug) it links to.
 */
import { Link } from '@tanstack/react-router';
import { FRONT_EMOJI } from '../fronts/useFronts';
import { NestedList } from './WikiArticle';
import { countLabel, useWikiIndex } from './wikiIndex';
import styles from './WikiIndexPage.module.css';

export function WikiThreadPage({ slug }: { slug: string }) {
  const { data, isLoading, isError } = useWikiIndex();

  if (isLoading) return <div className={styles.page}><div className={styles.empty}>Loading&hellip;</div></div>;
  if (isError || !data) {
    return <div className={styles.page}><div className={styles.empty}>Sign in to see the wiki.</div></div>;
  }

  // Find this thread, and the front it is filed under.
  const front = data.fronts.find((each) => each.threads.some((thread) => thread.slug === slug));
  const thread = front?.threads.find((each) => each.slug === slug);
  if (!front || !thread) {
    return (
      <div className={styles.page}>
        <Link className={styles.crumb} to="/wiki">&larr; Wiki</Link>
        <div className={styles.empty}>There is no thread called &ldquo;{slug}&rdquo;.</div>
      </div>
    );
  }

  const everyThread = data.fronts.flatMap((each) => each.threads);
  const parents = everyThread.filter((each) => thread.parents.includes(each.slug));
  // The threads one step under this one: those that name it as a parent.
  // Each is a link to its own page, which lists what is under it in turn.
  const below = everyThread.filter((each) => each.parents.includes(slug));
  const frontNames = new Map(data.fronts.map((each) => [each.id, each.name]));

  return (
    <div className={styles.page}>
      <Link className={styles.crumb} to="/wiki">
        &larr; Wiki &rsaquo; {FRONT_EMOJI[front.id] ?? '🏷️'} {front.name}
      </Link>

      <article className={styles.article}>
        <h2 className={styles.articleTitle}>{thread.name}</h2>
        <div className={styles.threadMeta}>
          {countLabel(thread.cards, 'card')}
          {thread.status ? ` · ${thread.status}` : ''}
          {thread.also.length
            ? ` · also under ${thread.also.map((frontId) => frontNames.get(frontId) ?? frontId).join(', ')}`
            : ''}
        </div>

        {thread.summary ? (
          <p className={styles.prose}>{thread.summary}</p>
        ) : (
          <p className={styles.empty}>No summary has been written of this thread yet.</p>
        )}

        <Link className={styles.openFull} to="/threads/$slug" params={{ slug: thread.slug }}>
          Open the full thread
        </Link>

        {parents.length ? (
          <section>
            <h3 className={styles.sectionTitle}>Part of</h3>
            <NestedList nested={parents.map((parent) => ({ thread: parent, children: [] }))} />
          </section>
        ) : null}

        {below.length ? (
          <section>
            <h3 className={styles.sectionTitle}>Pages under this one</h3>
            <NestedList nested={below.map((child) => ({ thread: child, children: [] }))} />
          </section>
        ) : null}

        {thread.people.length ? (
          <section>
            <h3 className={styles.sectionTitle}>People</h3>
            <div className={styles.links}>
              {thread.people.map((person) => (
                <Link key={person.slug} className={styles.link} to="/person/$slug" params={{ slug: person.slug }}>
                  {person.name}
                </Link>
              ))}
            </div>
          </section>
        ) : null}
      </article>
    </div>
  );
}
