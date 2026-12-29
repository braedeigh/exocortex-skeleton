import { useLayoutEffect, useRef, useState } from 'react';
import { askApi, type AskMessage, type AskSource } from './api';
import { AskMarkdown } from './AskMarkdown';
import { copyText } from './copy';
import { useSmoothText } from './hooks';
import { CheckIcon, CopyIcon, EditIcon, FileIcon, GlobeIcon, RetryIcon } from './icons';
import styles from './AskPage.module.css';

/**
 * Messages.tsx — one turn of the conversation each.
 *
 * Her messages are soft rounded bubbles on the right, in the sans, with any
 * pictures or files she attached above them; the last one can be edited and
 * sent again. Claude's replies have no bubble: Markdown set in the reading
 * serif, the sources it used as small chips underneath, then Copy (and, on
 * the latest reply, Retry) as quiet icon buttons that stay faint until
 * hovered — always visible on a touch screen.
 *
 * A reply still being written shows its words as they arrive, smoothed
 * (useSmoothText), and a softly pulsing mark with what it's doing, until the
 * first words come.
 */

export function UserMessage({ chatId, message, editable, busy, onEdit }: {
  chatId: string;
  message: AskMessage;
  editable: boolean;
  busy: boolean;
  onEdit: (text: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(message.body);
  const area = useRef<HTMLTextAreaElement>(null);

  // Grow the editing box with its text, the way the composer does.
  useLayoutEffect(() => {
    const box = area.current;
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = `${Math.min(box.scrollHeight, window.innerHeight * 0.4)}px`;
  }, [draft, editing]);

  if (editing) {
    return (
      <div className={styles.userTurn}>
        <div className={`${styles.userBubble} ${styles.userEditing}`}>
          <textarea ref={area} className={styles.editInput} value={draft} onChange={(event) => setDraft(event.target.value)} autoFocus aria-label="Edit message" />
          <div className={styles.editBar}>
            <button type="button" className={styles.quietButton} onClick={() => setEditing(false)}>
              Cancel
            </button>
            <button
              type="button"
              className={styles.solidButton}
              disabled={!draft.trim() || busy}
              onClick={() => {
                setEditing(false);
                onEdit(draft.trim());
              }}
            >
              Send
            </button>
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className={styles.userTurn}>
      {message.attachments.length > 0 && (
        <div className={styles.userFiles}>
          {message.attachments.map((file) =>
            file.kind === 'image' ? (
              <a key={file.id} href={askApi.fileUrl(chatId, file.id)} target="_blank" rel="noreferrer">
                <img src={askApi.fileUrl(chatId, file.id)} alt={file.name} className={styles.userImage} />
              </a>
            ) : (
              <a key={file.id} href={askApi.fileUrl(chatId, file.id)} target="_blank" rel="noreferrer" className={styles.userFile}>
                <FileIcon />
                <span>{file.name}</span>
              </a>
            ),
          )}
        </div>
      )}
      {message.body && <div className={styles.userBubble}>{message.body}</div>}
      {editable && (
        <div className={`${styles.actions} ${styles.userActions}`}>
          <button
            type="button"
            className={styles.actionButton}
            onClick={() => {
              setDraft(message.body);
              setEditing(true);
            }}
            disabled={busy}
            aria-label="Edit message"
            title="Edit"
          >
            <EditIcon />
          </button>
        </div>
      )}
    </div>
  );
}

function SourceChips({ sources }: { sources: AskSource[] }) {
  if (!sources.length) return null;
  return (
    <div className={styles.sources}>
      {sources.map((source) => (
        <a key={source.url} href={source.url} target="_blank" rel="noopener noreferrer" className={styles.sourceChip} title={source.title || source.url}>
          <GlobeIcon />
          <span>{source.title ? source.title : source.site}</span>
          {source.title && <span className={styles.sourceSite}>{source.site}</span>}
        </a>
      ))}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className={styles.actionButton}
      aria-label="Copy reply"
      title="Copy"
      onClick={async () => {
        if (await copyText(text)) {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        }
      }}
    >
      {copied ? <CheckIcon /> : <CopyIcon />}
    </button>
  );
}

export function ThinkingMark({ label }: { label: string }) {
  return (
    <div className={styles.thinking} role="status">
      <span className={styles.thinkingMark} aria-hidden="true" />
      <span className={styles.thinkingLabel}>{label}</span>
    </div>
  );
}

export function AssistantMessage({ message, live, latest, busy, onRetry }: {
  message: AskMessage;
  live: { text: string; status: string } | null;
  latest: boolean;
  busy: boolean;
  onRetry: () => void;
}) {
  const writing = message.status === 'pending';
  const text = useSmoothText(writing ? (live?.text ?? '') : message.body, writing);
  return (
    <div className={styles.assistantTurn}>
      {text ? <AskMarkdown text={text} /> : null}
      {/* The pulsing mark: before the first words, and again whenever it
          goes off to search or read between them. */}
      {writing && (!text || live?.status) ? <ThinkingMark label={live?.status || 'Thinking'} /> : null}
      {message.status === 'stopped' && <p className={styles.replyNote}>Stopped.</p>}
      {message.status === 'error' && <p className={styles.replyError}>{message.error || 'Something went wrong.'}</p>}
      {!writing && <SourceChips sources={message.sources} />}
      {!writing && (
        <div className={`${styles.actions} ${latest ? styles.actionsLatest : ''}`}>
          {message.body && <CopyButton text={message.body} />}
          {latest && (
            <button type="button" className={styles.actionButton} onClick={onRetry} disabled={busy} aria-label="Retry" title="Retry">
              <RetryIcon />
            </button>
          )}
        </div>
      )}
    </div>
  );
}
