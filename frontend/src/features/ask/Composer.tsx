import { forwardRef, useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent, type KeyboardEvent } from 'react';
import type { AskAttachment } from './api';
import { ArrowUpIcon, CloseIcon, FileIcon, PaperclipIcon, StopIcon } from './icons';
import styles from './AskPage.module.css';

/**
 * Composer.tsx — Ask's input card, the hero of the page.
 *
 * A big rounded card: attached files sit along its top, then the text box,
 * which grows as she types (up to about 40% of the screen), then a row of
 * round buttons — attach on the left; the model and a solid send circle on
 * the right. The send circle dims until there's something to send, and turns
 * into Stop while a reply is being written.
 *
 * Enter sends and Shift+Enter starts a new line, on a keyboard. On a phone
 * (a coarse pointer) Enter is a new line and the circle sends, the way a
 * phone keyboard expects.
 */

export interface PendingFile {
  key: string;
  name: string;
  preview: string | null;
  uploaded: AskAttachment | null;
  error: string | null;
}

interface ComposerProps {
  text: string;
  onText: (text: string) => void;
  files: PendingFile[];
  onAddFiles: (files: File[]) => void;
  onRemoveFile: (key: string) => void;
  onSend: () => void;
  onStop: () => void;
  replying: boolean;
  model: string;
  models: string[];
  onModel: (model: string) => void;
  placeholder: string;
  autoFocus?: boolean;
}

const MODEL_NAMES: Record<string, string> = { sonnet: 'Sonnet', opus: 'Opus', haiku: 'Haiku' };

function coarsePointer(): boolean {
  return typeof window !== 'undefined' && window.matchMedia('(pointer: coarse)').matches;
}

export const Composer = forwardRef<HTMLDivElement, ComposerProps>(function Composer(props, ref) {
  const { text, onText, files, onAddFiles, onRemoveFile, onSend, onStop, replying, model, models, onModel, placeholder, autoFocus } = props;
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const uploading = files.some((file) => !file.uploaded && !file.error);
  const ready = (text.trim().length > 0 || files.some((file) => file.uploaded)) && !uploading;

  // Grow the box with its text: measure the text's own height each change,
  // capped at 40% of the screen, past which the box scrolls.
  useLayoutEffect(() => {
    const area = box.current;
    if (!area) return;
    area.style.height = 'auto';
    area.style.height = `${Math.min(area.scrollHeight, window.innerHeight * 0.4)}px`;
  }, [text]);

  useEffect(() => {
    if (autoFocus && !coarsePointer()) box.current?.focus();
  }, [autoFocus]);

  const keyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || coarsePointer()) return;
    event.preventDefault();
    if (ready && !replying) onSend();
  };

  // Pasted pictures and files are attached, not pasted as text.
  const paste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    const pasted = Array.from(event.clipboardData.files);
    if (pasted.length) {
      event.preventDefault();
      onAddFiles(pasted);
    }
  };

  return (
    <div ref={ref} className={`${styles.composer} ${focused ? styles.composerFocused : ''}`}>
      {files.length > 0 && (
        <div className={styles.attachRow}>
          {files.map((file) => (
            <div key={file.key} className={`${styles.attachChip} ${file.error ? styles.attachError : ''}`} title={file.error ?? file.name}>
              {file.preview ? <img src={file.preview} alt="" className={styles.attachThumb} /> : <span className={styles.attachIcon}><FileIcon /></span>}
              <span className={styles.attachName}>{file.error ?? file.name}</span>
              {!file.uploaded && !file.error && <span className={styles.attachBusy} aria-label="Uploading" />}
              <button type="button" className={styles.attachRemove} onClick={() => onRemoveFile(file.key)} aria-label={`Remove ${file.name}`}>
                <CloseIcon />
              </button>
            </div>
          ))}
        </div>
      )}
      <textarea
        ref={box}
        className={styles.input}
        value={text}
        rows={1}
        placeholder={placeholder}
        onChange={(event) => onText(event.target.value)}
        onKeyDown={keyDown}
        onPaste={paste}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        aria-label="Message"
      />
      <div className={styles.composerBar}>
        <button type="button" className={styles.roundButton} onClick={() => picker.current?.click()} aria-label="Attach files">
          <PaperclipIcon />
        </button>
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          accept="image/png,image/jpeg,image/gif,image/webp,application/pdf,text/*,.md,.csv,.json,.py,.ts,.tsx,.js,.html,.css,.yaml,.yml,.toml,.sql,.sh"
          onChange={(event) => {
            onAddFiles(Array.from(event.target.files ?? []));
            event.target.value = '';
          }}
        />
        <span className={styles.barSpacer} />
        <label className={styles.modelPick}>
          <span className={styles.srOnly}>Model</span>
          <select value={model} onChange={(event) => onModel(event.target.value)}>
            {models.map((choice) => (
              <option key={choice} value={choice}>
                {MODEL_NAMES[choice] ?? choice}
              </option>
            ))}
          </select>
        </label>
        {replying ? (
          <button type="button" className={`${styles.sendButton} ${styles.sendLive}`} onClick={onStop} aria-label="Stop">
            <StopIcon />
          </button>
        ) : (
          <button type="button" className={`${styles.sendButton} ${ready ? styles.sendLive : ''}`} onClick={onSend} disabled={!ready} aria-label="Send">
            <ArrowUpIcon />
          </button>
        )}
      </div>
    </div>
  );
});
