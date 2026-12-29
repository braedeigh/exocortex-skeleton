import { useEffect, useState } from 'react';
import type { AskProfile } from './api';
import { CloseIcon } from './icons';
import styles from './AskPage.module.css';

/**
 * ProfileDialog.tsx — "About you": the only things Ask knows about her.
 *
 * Her first name (for the greeting), one or two lines Claude is told about
 * her, and which model new chats start on. Saved to ask_profile.json in her
 * data folder (askstore.save_profile). A line change reaches new chats; a
 * chat already going keeps the instructions it started with.
 */
export function ProfileDialog({ profile, onClose, onSave }: {
  profile: AskProfile;
  onClose: () => void;
  onSave: (changes: Partial<AskProfile>) => Promise<void>;
}) {
  const [name, setName] = useState(profile.name);
  const [about, setAbout] = useState(profile.about);
  const [model, setModel] = useState(profile.model);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const escape = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [onClose]);

  return (
    <div className={styles.dialogBackdrop} onClick={onClose}>
      <div className={styles.dialog} role="dialog" aria-modal="true" aria-label="About you" onClick={(event) => event.stopPropagation()}>
        <div className={styles.dialogHead}>
          <h2>About you</h2>
          <button type="button" className={styles.iconButton} onClick={onClose} aria-label="Close">
            <CloseIcon />
          </button>
        </div>
        <p className={styles.dialogNote}>This is all Ask knows about you. Keep it short: it's a search companion, not your exocortex.</p>
        <label className={styles.field}>
          <span>What to call you</span>
          <input value={name} maxLength={60} onChange={(event) => setName(event.target.value)} />
        </label>
        <label className={styles.field}>
          <span>A line or two about you</span>
          <textarea value={about} rows={3} maxLength={600} onChange={(event) => setAbout(event.target.value)} />
        </label>
        <label className={styles.field}>
          <span>Model for new chats</span>
          <select value={model} onChange={(event) => setModel(event.target.value)}>
            {profile.models.map((choice) => (
              <option key={choice} value={choice}>
                {choice[0].toUpperCase() + choice.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <div className={styles.dialogBar}>
          <button type="button" className={styles.quietButton} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className={styles.solidButton}
            disabled={saving}
            onClick={async () => {
              setSaving(true);
              try {
                await onSave({ name, about, model });
                onClose();
              } finally {
                setSaving(false);
              }
            }}
          >
            Save
          </button>
        </div>
      </div>
    </div>
  );
}
