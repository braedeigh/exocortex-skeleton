import { useEffect, useRef, useState } from 'react';
import type { AskChatSummary } from './api';
import { DotsIcon, PersonIcon, PlusIcon, SearchIcon, SidebarIcon } from './icons';
import styles from './AskPage.module.css';

/**
 * Sidebar.tsx — the quiet column of past chats.
 *
 * New chat and a search box at the top, then every chat, newest first, in
 * three groups — Today, Yesterday, Earlier. Each row's "⋯" button opens
 * Rename and Delete; Delete asks first. "About you" at the bottom edits the
 * lines Ask knows about her. On a desktop it folds away to a slim rail; on a
 * phone it's a drawer over the page (AskPage decides which).
 */

interface SidebarProps {
  chats: AskChatSummary[];
  activeId: string | null;
  search: string;
  onSearch: (search: string) => void;
  onOpen: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onCollapse: () => void;
  onProfile: () => void;
}

function dayGroup(updatedAt: string, now: Date): 'Today' | 'Yesterday' | 'Earlier' {
  const day = new Date(updatedAt);
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  if (day >= start) return 'Today';
  const yesterday = new Date(start);
  yesterday.setDate(start.getDate() - 1);
  return day >= yesterday ? 'Yesterday' : 'Earlier';
}

function ChatRow({ chat, active, onOpen, onRename, onDelete }: {
  chat: AskChatSummary;
  active: boolean;
  onOpen: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
}) {
  const [menu, setMenu] = useState<'closed' | 'open' | 'confirm'>('closed');
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState(chat.title);
  const row = useRef<HTMLDivElement>(null);

  // Close the menu on a tap anywhere else.
  useEffect(() => {
    if (menu === 'closed') return;
    const away = (event: PointerEvent) => {
      if (row.current && !row.current.contains(event.target as Node)) setMenu('closed');
    };
    document.addEventListener('pointerdown', away);
    return () => document.removeEventListener('pointerdown', away);
  }, [menu]);

  if (renaming) {
    const finish = (save: boolean) => {
      setRenaming(false);
      if (save && draft.trim() && draft.trim() !== chat.title) onRename(draft.trim());
    };
    return (
      <div className={`${styles.chatRow} ${styles.chatRowActive}`}>
        <input
          className={styles.renameInput}
          value={draft}
          autoFocus
          maxLength={80}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={() => finish(true)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') finish(true);
            if (event.key === 'Escape') finish(false);
          }}
          aria-label="Chat title"
        />
      </div>
    );
  }

  return (
    <div ref={row} className={`${styles.chatRow} ${active ? styles.chatRowActive : ''} ${menu !== 'closed' ? styles.chatRowMenu : ''}`}>
      <button type="button" className={styles.chatOpen} onClick={onOpen} title={chat.title}>
        {chat.running && <span className={styles.chatLive} aria-label="Replying" />}
        <span className={styles.chatTitle}>{chat.title}</span>
      </button>
      <button type="button" className={styles.chatMore} onClick={() => setMenu(menu === 'closed' ? 'open' : 'closed')} aria-label={`Options for ${chat.title}`}>
        <DotsIcon />
      </button>
      {menu === 'open' && (
        <div className={styles.menu} role="menu">
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setMenu('closed');
              setDraft(chat.title);
              setRenaming(true);
            }}
          >
            Rename
          </button>
          <button type="button" role="menuitem" className={styles.menuDanger} onClick={() => setMenu('confirm')}>
            Delete
          </button>
        </div>
      )}
      {menu === 'confirm' && (
        <div className={styles.menu} role="alertdialog" aria-label="Delete this chat?">
          <p className={styles.menuAsk}>Delete this chat? This can't be undone.</p>
          <div className={styles.menuChoices}>
            <button type="button" onClick={() => setMenu('closed')}>
              Cancel
            </button>
            <button
              type="button"
              className={styles.menuDangerSolid}
              onClick={() => {
                setMenu('closed');
                onDelete();
              }}
            >
              Delete
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function Sidebar(props: SidebarProps) {
  const { chats, activeId, search, onSearch, onOpen, onNew, onRename, onDelete, onCollapse, onProfile } = props;
  const now = new Date();
  const groups: Record<string, AskChatSummary[]> = { Today: [], Yesterday: [], Earlier: [] };
  for (const chat of chats) groups[dayGroup(chat.updated_at, now)].push(chat);

  return (
    <nav className={styles.sidebar} aria-label="Chats">
      <div className={styles.sideTop}>
        <button type="button" className={styles.iconButton} onClick={onCollapse} aria-label="Hide chats">
          <SidebarIcon />
        </button>
        <span className={styles.sideName}>Ask</span>
      </div>
      <button type="button" className={styles.newChat} onClick={onNew}>
        <span className={styles.newChatPlus}>
          <PlusIcon />
        </span>
        New chat
      </button>
      <label className={styles.search}>
        <SearchIcon />
        <input type="search" value={search} placeholder="Search chats" onChange={(event) => onSearch(event.target.value)} aria-label="Search chats" />
      </label>
      <div className={styles.chatList}>
        {chats.length === 0 && <p className={styles.sideEmpty}>{search ? 'No chats match.' : 'Your chats will appear here.'}</p>}
        {(['Today', 'Yesterday', 'Earlier'] as const).map((name) =>
          groups[name].length ? (
            <section key={name} className={styles.chatGroup}>
              <h3>{name}</h3>
              {groups[name].map((chat) => (
                <ChatRow
                  key={chat.id}
                  chat={chat}
                  active={chat.id === activeId}
                  onOpen={() => onOpen(chat.id)}
                  onRename={(title) => onRename(chat.id, title)}
                  onDelete={() => onDelete(chat.id)}
                />
              ))}
            </section>
          ) : null,
        )}
      </div>
      <button type="button" className={styles.sideFoot} onClick={onProfile}>
        <PersonIcon />
        About you
      </button>
    </nav>
  );
}
