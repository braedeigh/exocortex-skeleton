/**
 * PrivateViewer — the full-screen viewer for one private view.
 *
 * What this is, in plain English: a grid of the files' previews; tap one to
 * see it big. "Save" hands the file to the phone's share sheet, where iOS
 * offers "Save Image" (to Photos) for a picture and "Save to Files" for
 * anything else. "Done" deletes the files on the server and closes.
 *
 * The files are fetched into memory as soon as the viewer opens, so Save can
 * open the share sheet straight from the tap: iOS refuses a share that isn't
 * started by a tap, and waiting on a download first would lose that. They're
 * dropped again when it closes. A browser without file sharing gets a
 * plain download instead.
 *
 * Touches: privateViewApi.ts, PrivateView.module.css, PrivateViewCard.tsx.
 */
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { Button } from '../../ui';
import { fileUrl, thumbUrl } from './privateViewApi';
import type { PrivateItem, PrivateView } from './privateViewApi';
import styles from './PrivateView.module.css';

interface Loaded {
  file: File;
  url: string;
}

// Fetch every file of the view into memory, once, while the viewer is open.
// Each becomes a File (for the share sheet) and an object URL (to show it).
// The URLs are revoked when the viewer closes, so nothing outlives it.
function useLoadedFiles(view: PrivateView) {
  const [loaded, setLoaded] = useState<Record<number, Loaded>>({});
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const urls: string[] = [];
    view.items.forEach((item) => {
      fetch(fileUrl(view, item), { credentials: 'include', cache: 'no-store', signal: controller.signal })
        .then((response) => {
          if (!response.ok) throw new Error(String(response.status));
          return response.blob();
        })
        .then((blob) => {
          const file = new File([blob], item.name, { type: item.mime || blob.type });
          const url = URL.createObjectURL(file);
          urls.push(url);
          setLoaded((current) => ({ ...current, [item.n]: { file, url } }));
        })
        .catch((err: unknown) => {
          if (!(err instanceof DOMException && err.name === 'AbortError')) setFailed(true);
        });
    });
    return () => {
      controller.abort();
      urls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [view]);
  return { loaded, failed };
}

// Save one file to the phone.
// The share sheet when the browser can share files (it can on iOS over
// HTTPS); otherwise an ordinary download of the in-memory copy.
async function save(item: PrivateItem, loaded: Loaded | undefined) {
  if (!loaded) return;
  const shareable = { files: [loaded.file] };
  if (typeof navigator.canShare === 'function' && navigator.canShare(shareable)) {
    try {
      await navigator.share(shareable);
      return;
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') return; // she closed the sheet
    }
  }
  const link = document.createElement('a');
  link.href = loaded.url;
  link.download = item.name;
  link.click();
}

function sizeText(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function PrivateViewer({
  view,
  onClose,
  onDone,
}: {
  view: PrivateView;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const { loaded, failed } = useLoadedFiles(view);
  const [open, setOpen] = useState<PrivateItem | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') (open ? setOpen(null) : onClose());
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  async function done() {
    setBusy(true);
    try {
      await onDone();
    } finally {
      setBusy(false);
      onClose();
    }
  }

  const current = open ? loaded[open.n] : undefined;

  return createPortal(
    <div className={styles.viewer} role="dialog" aria-label={view.label}>
      <div className={styles.bar}>
        {open ? (
          <Button type="button" variant="secondary" onClick={() => setOpen(null)}>
            ‹ All
          </Button>
        ) : (
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
        )}
        <span className={styles.title}>{open ? open.name : view.label}</span>
        <Button type="button" disabled={busy} data-track="private-view-done" onClick={() => void done()}>
          Done
        </Button>
      </div>

      {failed ? <p className={styles.note}>Some files couldn’t be loaded — the view may have expired.</p> : null}

      {open ? (
        <div className={styles.big}>
          {open.kind === 'image' ? (
            current ? <img className={styles.bigImage} src={current.url} alt={open.name} /> : <p className={styles.note}>Loading…</p>
          ) : open.kind === 'pdf' && current ? (
            <iframe className={styles.bigFrame} src={current.url} title={open.name} />
          ) : (
            <p className={styles.note}>No preview for this file. Save it to open it.</p>
          )}
          <div className={styles.saveRow}>
            <Button type="button" disabled={!current} data-track="private-view-save" onClick={() => void save(open, current)}>
              {open.kind === 'image' ? 'Save to Photos…' : 'Save to Files…'}
            </Button>
          </div>
        </div>
      ) : (
        <div className={styles.grid}>
          {view.items.map((item, index) => (
            <button key={item.n} type="button" className={styles.tile} onClick={() => setOpen(item)}>
              {item.has_thumb ? (
                <img className={styles.thumb} src={thumbUrl(view, item)} alt="" />
              ) : (
                <span className={styles.icon}>{item.kind === 'pdf' ? 'PDF' : 'FILE'}</span>
              )}
              <span className={styles.caption}>
                {index + 1}. {item.name}
              </span>
              <span className={styles.size}>{sizeText(item.size)}</span>
            </button>
          ))}
        </div>
      )}
    </div>,
    document.body,
  );
}
