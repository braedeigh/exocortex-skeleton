# Notebooks — design of record

**What this is.** A notebook is a place the owner keeps notes about one thing —
a book she's writing, say — the way the journal keeps her day: every message
she types into it is saved word for word, with its time, automatically. But
it is its **own section**: notebook entries are never journal cards, so they
never show on the journal page, in the Keeper's day reads, in search, or in
the nightly filing. Built 2026-12-02.

Prompts, distilled: "make my notes kinda work the same as the journal, where
I can journal the notes the same way as the journal" · "please just put what
I've said verbatim more than anything else" · where it lives: "in my
'personal' sessions area".

## The rules (carried over from `journal-database.md`)

1. **The database is the truth.** Entries are rows in exo.db. The notebook's
   markdown file in the vault is a view, redrawn from the rows after every
   write. Never edit it by hand; a hand edit is overwritten by the next write.
2. **24 hours to fix, then frozen.** An entry can be edited or deleted for 24
   hours after it was saved (`saved_at`), then never — enforced by SQLite
   triggers. `saved_at` itself can't change. Every edit appends a before/after
   row to `notebook_entry_edits`, which is append-only.
3. **Later thoughts on a locked entry are new entries** that answer it
   (`reply_to`), saved today.
4. **Saving never fails because of the database.** A write that can't happen
   goes to `CONTENT_DIR/_system/data/notebook_holding.jsonl` and is drained on
   the next write and every minute by the reconciler's cron
   (`reconcile_transcripts.py`, beside the journal's own drain).
5. **Every word stays in git.** The vault's hourly `scripts/exo_db_dumps.py`
   writes `data/notebooks/` (see "Export"); `--load` puts it back.
6. **Words are kept exactly.** Only trailing newlines are trimmed. Typos stay.

**Shared, not copied.** The lock triggers come from
`journaldb.lock_triggers()` and the append-only ones from
`journaldb.append_only_triggers()` — the journal's own `SCHEMA` is built with
the same two functions (its trigger text is byte-for-byte what it was), so the
rule has one text. The fingerprint, clock (`now_text`, `is_locked`,
`locks_at`), write-lock wait (`begin_immediate`) and database lookup
(`db_path`) are journaldb's too. The export reuses `journal_export`'s file
helpers. What is notebook-only: the tables, the id minting against its own
table, its holding file, and the renderer.

## The tables (`tools/stream/notebookdb.py`, built by sqlstore rung 62)

- `notebooks(slug PK, name, out_file, header, kept_intro, kept_reply, created_at)`
  — one per notebook. Defined in her data with `notebookdb.py define`; nothing
  in the code names a notebook. `out_file` is relative to the vault root
  (`CONTENT_DIR`'s parent); a path that escapes the vault is refused.
  `kept_intro` / `kept_reply` are the bracketed lines the file shows around a
  kept session reply (NULL → the defaults in notebookdb.py).
- `notebook_entries(id PK, notebook, who, said_at, body, label, fingerprint,
  door, session, reply_to, seq UNIQUE, saved_at, deleted_at, deleted_by)`.
  - `id` — the journal's readable shape (`2026-12-02.2302b`), unique across
    notebooks, never reused.
  - `who` — `B` her words · `K` a session's words she chose to keep · `S`
    context (a bracketed note, nobody's words).
  - `door` — `chat` · `web` (the notebook page's box) · `highlight` ·
    `import` · `cli`.
  - `reply_to` — her words answering a kept K entry, or a later note on any
    entry.
  - `seq` — save order, so entries said in the same second keep their order.
  - Fingerprint = sha256(`who\nsaid_at\nbody`), as for cards.
- `notebook_entry_edits(id, entry_id, edited_at, by, before, after)` — append-only.
- Triggers: `notebook_entries_locked_update` (id, notebook, who, said_at,
  body, label, fingerprint, reply_to, deleted_at), `_saved_at_fixed`,
  `_locked_delete`, `notebook_entry_edits_append_only_*`.

## The file

Header, then per entry, oldest first (`said_at`, then `seq`):

```
**2026-08-20 10:53** (label, if any)

> her words
>
> a second paragraph
```

- `S` → `[its words]`, inside the block before it when said in the same minute.
- `K` → `kept_intro`, the quote; her `B` entries answering it follow under
  `kept_reply` in the same block.
- A `B` answering a non-K entry is its own block, its time line saying
  `(a later note on <that entry's time>)`.

## Where she types

1. **A notebook chat.** A conversation's index entry carries `notebook:
   <slug>` (the ✎ settings dialog, or `POST
   /api/observatory/conversation/<id>/settings {notebook}`, validated against
   known notebooks). Every on-the-record, non-slash message she sends there is
   saved as a `B` entry, `door=chat`, `session=<conv id>`, **before the model
   runs** — in both the direct send and the batched/queued delivery
   (`_deliver_lines`). Off-the-record sends are not saved.
   - **Notebook wins over journal.** A conversation with both `notebook` and
     `journal: true` saves to the notebook and mints no journal card; it still
     leaves the off-record breadcrumb (`terminal._note_off_record`) so the
     journal's fallback capture doors don't mint it either.
   - Only the server door exists for notebooks: a failed save is logged to
     the same capture-failure log as the journal's (`_log_capture_failure`),
     not retried. The holding file covers database failures.
   - ✦ on a reply and highlight-to-keep in a notebook chat save to the
     notebook: the kept words as a `K` entry (or `B` if she highlighted her
     own), her note as a `B` entry answering it, `door=highlight`.
2. **The notebook page** (`/notebook/<slug>`): every entry, the quick typing
   box (saves now, `door=web`, no reply), edit/delete inside 24 hours, "+ note"
   after, and "Talk it through", which opens her newest open Personal chat
   with this notebook or starts one.

The Personal room on the Observatory shows one card per notebook at its top
(`GET /api/notebooks`); a notebook chat shows "📓 saving to <name>" at its top.

## API (`routes/notebooks.py`)

- `GET /api/notebooks` → `{notebooks: [{slug, name, last_said_at, entries, conversation}]}`
- `GET /api/notebooks/<slug>` → `{notebook, entries}`; each entry has `editable`, `locks_at`, `edited`, `reply_context`.
- `POST /api/notebooks/<slug>/add {body}` · `/update {id, body}` · `/delete {id}` (409 once locked, with a sentence) · `/note {on, body}` · `/talk` → `{conversation}`.

## Export

`data/notebooks/` in the vault: `schema.sql`, `notebooks.sql`,
`entries/<slug>.jsonl` (one entry per line, every column, in `seq` order),
`edits.sql`. Written only when changed. `load` adds notebooks, then entries in
`seq` order (a reply's target first), then edits; it never changes a row.

## Not part of notebooks, on purpose

Labels/threads/people filing, journal search, a fallback capture door
(hook/reconciler) for notebook chats.
