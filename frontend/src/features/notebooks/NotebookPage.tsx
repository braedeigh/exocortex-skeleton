/**
 * NotebookPage — one notebook: every entry, oldest first with the newest at
 * the bottom (the way its markdown file reads), and a typing box at the foot.
 *
 * A notebook keeps her notes about one thing word for word, like the journal,
 * but in its own section (docs/notebooks.md). Her words are shown exactly as
 * typed — plain text, line breaks kept, nothing rendered or tidied.
 *
 * Each entry follows the journal's 24-hour window: for a day after it's saved
 * it has a pencil (edit, or delete after a confirm), with a quiet "locks at …"
 * line. After that its words are fixed and the pencil becomes "+ note", which
 * saves a later note answering it. A session's words she chose to keep (K)
 * are marked as such; context lines (S) are muted, in brackets.
 *
 * The box at the bottom saves at once with no reply. "Talk it through" opens
 * her chat for this notebook in the Personal room (or starts one), where every
 * message she sends is saved here too.
 *
 * Reached from the notebook's card at the top of the Personal room
 * (NotebookCard.tsx) and the line at the top of a notebook chat
 * (NotebookLine.tsx). Calls: ./api.ts.
 *
 * Prompt: "make my notes kinda work the same as the journal, where I can
 * journal the notes the same way as the journal" — living "in my 'personal'
 * sessions area".
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { Button } from '../../ui';
import {
  addEntry,
  addNote,
  deleteEntry,
  entryClock,
  entryDate,
  getNotebook,
  talkItThrough,
  updateEntry,
  type NotebookEntry,
  type NotebookPageData,
} from './api';
import styles from './NotebookPage.module.css';

const WHO_LABEL: Record<NotebookEntry['who'], string> = {
  B: 'You',
  K: 'Kept from a session',
  S: 'Context',
};

export function NotebookPage({ slug }: { slug: string }) {
  const navigate = useNavigate();
  const [data, setData] = useState<NotebookPageData | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const firstLoad = useRef(true);

  // Load (and reload after every change) the whole notebook.
  const load = useCallback(
    (signal?: AbortSignal) =>
      getNotebook(slug, signal)
        .then((next) => {
          setData(next);
          setFailed(null);
        })
        .catch((error: unknown) => {
          if (signal?.aborted) return;
          setFailed(error instanceof Error ? error.message : 'Couldn’t load this notebook.');
        }),
    [slug],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Open at the newest entry, the way the file ends.
  useEffect(() => {
    if (data && firstLoad.current) {
      firstLoad.current = false;
      bottomRef.current?.scrollIntoView({ block: 'end' });
    }
  }, [data]);

  // Save the typing box. A held save (the database was busy) still counts:
  // it lands within the minute, so say that rather than an error.
  const save = () => {
    const body = draft;
    if (!body.trim() || saving) return;
    setSaving(true);
    addEntry(slug, body)
      .then((saved) => {
        setDraft('');
        setNotice('held' in saved ? 'Saved — it will show here within a minute.' : null);
        return load();
      })
      .then(() => bottomRef.current?.scrollIntoView({ block: 'end', behavior: 'smooth' }))
      .catch((error: unknown) => setNotice(error instanceof Error ? error.message : 'Couldn’t save that.'))
      .finally(() => setSaving(false));
  };

  const talk = () => {
    talkItThrough(slug)
      .then(({ conversation }) =>
        navigate({ to: '/observatory/$botId', params: { botId: 'session' }, search: { conv: conversation } }),
      )
      .catch((error: unknown) => setNotice(error instanceof Error ? error.message : 'Couldn’t open the chat.'));
  };

  if (failed && !data) {
    return (
      <div className={styles.page}>
        <p className={styles.error}>{failed}</p>
      </div>
    );
  }
  if (!data) {
    return <div className={styles.page} aria-busy="true" />;
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <Button variant="ghost" onClick={() => void navigate({ to: '/observatory' })}>
          ← Personal
        </Button>
        <h1 className={styles.title}>
          <span aria-hidden="true">📓</span> {data.notebook.name}
        </h1>
        <Button variant="secondary" onClick={talk} data-track="notebook-talk">
          Talk it through
        </Button>
      </header>
      <p className={styles.blurb}>
        Every word kept as you typed it, oldest first. Entries can be changed for a day after they’re
        saved, then they lock — add a note instead.
      </p>

      {data.entries.length === 0 ? <p className={styles.empty}>Nothing here yet.</p> : null}
      <ol className={styles.entries}>
        {data.entries.map((entry) => (
          <EntryRow key={entry.id} slug={slug} entry={entry} onChanged={() => void load()} />
        ))}
      </ol>
      <div ref={bottomRef} />

      <div className={styles.composer}>
        <textarea
          className={styles.input}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              save();
            }
          }}
          placeholder={`A note for ${data.notebook.name}…`}
          aria-label={`A note for ${data.notebook.name}`}
          rows={3}
        />
        <Button onClick={save} disabled={!draft.trim() || saving} data-track="notebook-add">
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </div>
      {notice ? <p className={styles.notice}>{notice}</p> : null}
    </div>
  );
}

/** One entry: its time, who, label, what it answers, its words, and the
 * 24-hour controls (pencil inside the window, "+ note" after). */
function EntryRow({ slug, entry, onChanged }: { slug: string; entry: NotebookEntry; onChanged: () => void }) {
  const [mode, setMode] = useState<'read' | 'edit' | 'note' | 'confirm-delete'>('read');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = (action: Promise<unknown>) => {
    setBusy(true);
    setError(null);
    action
      .then(() => {
        setMode('read');
        onChanged();
      })
      .catch((failure: unknown) => setError(failure instanceof Error ? failure.message : 'That didn’t work.'))
      .finally(() => setBusy(false));
  };

  const rowClass = [styles.entry, entry.who === 'S' ? styles.context : '', entry.who === 'K' ? styles.kept : '']
    .filter(Boolean)
    .join(' ');

  return (
    <li className={rowClass} id={`entry-${entry.id}`}>
      <div className={styles.meta}>
        {/* Who, when and the label wrap among themselves; the button keeps its place. */}
        <span className={styles.metaText}>
          <span className={[styles.who, styles[`who_${entry.who}`]].join(' ')}>{WHO_LABEL[entry.who]}</span>
          <span className={styles.time}>
            {entryDate(entry.ts)} · {entryClock(entry.ts)}
          </span>
          {entry.label ? <span className={styles.label}>({entry.label})</span> : null}
          {entry.edited ? <span className={styles.edited}>edited</span> : null}
        </span>
        {mode === 'read' && entry.editable ? (
          <button
            type="button"
            className={styles.action}
            aria-label="Change this entry"
            onClick={() => {
              setText(entry.body);
              setMode('edit');
            }}
          >
            ✎
          </button>
        ) : null}
        {/* A context line is nobody's words, so it takes no later note. */}
        {mode === 'read' && !entry.editable && entry.who !== 'S' ? (
          <button
            type="button"
            className={styles.action}
            onClick={() => {
              setText('');
              setMode('note');
            }}
          >
            + note
          </button>
        ) : null}
      </div>

      {entry.reply_context ? (
        <a className={styles.replyChip} href={`#entry-${entry.reply_context.id}`}>
          ↪ {entryDate(entry.reply_context.ts)}: ‘{entry.reply_context.snippet}’
        </a>
      ) : null}

      {mode === 'edit' ? (
        <div className={styles.editBox}>
          <textarea
            className={styles.input}
            value={text}
            onChange={(event) => setText(event.target.value)}
            aria-label="The entry’s words"
            rows={Math.min(12, Math.max(3, text.split('\n').length + 1))}
          />
          {entry.locks_at ? (
            <p className={styles.lockNote}>
              Can be changed or deleted until {entryClock(entry.locks_at)} on {entryDate(entry.locks_at)}.
            </p>
          ) : null}
          <div className={styles.buttons}>
            <Button onClick={() => run(updateEntry(slug, entry.id, text))} disabled={busy || !text.trim()}>
              Save
            </Button>
            <Button variant="secondary" onClick={() => setMode('read')} disabled={busy}>
              Cancel
            </Button>
            <span className={styles.spacer} />
            <Button variant="danger" onClick={() => setMode('confirm-delete')} disabled={busy}>
              Delete
            </Button>
          </div>
        </div>
      ) : mode === 'confirm-delete' ? (
        <div className={styles.editBox}>
          <p className={styles.body}>{entry.body}</p>
          <p className={styles.confirm}>Delete this entry?</p>
          <div className={styles.buttons}>
            <Button variant="danger" onClick={() => run(deleteEntry(slug, entry.id))} disabled={busy}>
              Delete it
            </Button>
            <Button variant="secondary" onClick={() => setMode('read')} disabled={busy}>
              Keep it
            </Button>
          </div>
        </div>
      ) : (
        <p className={styles.body}>{entry.who === 'S' ? `[${entry.body}]` : entry.body}</p>
      )}

      {mode === 'note' ? (
        <div className={styles.editBox}>
          <textarea
            className={styles.input}
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder="A later note on this…"
            aria-label="A later note on this entry"
            rows={3}
          />
          <div className={styles.buttons}>
            <Button onClick={() => run(addNote(slug, entry.id, text))} disabled={busy || !text.trim()}>
              Save note
            </Button>
            <Button variant="secondary" onClick={() => setMode('read')} disabled={busy}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
      {error ? <p className={styles.error}>{error}</p> : null}
    </li>
  );
}
