import '@fontsource-variable/source-serif-4/opsz.css';
import '@fontsource-variable/source-serif-4/opsz-italic.css';
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type DragEvent } from 'react';
import { useNavigate, useParams } from '@tanstack/react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { DESKTOP_QUERY, useMediaQuery } from '../../shell/useMediaQuery';
import { askApi, followReply, type AskChatPayload, type AskProfile } from './api';
import { Composer, type PendingFile } from './Composer';
import { useAskTone } from './hooks';
import { PlusIcon, SidebarIcon } from './icons';
import { AssistantMessage, UserMessage } from './Messages';
import { ProfileDialog } from './ProfileDialog';
import { Sidebar } from './Sidebar';
import styles from './AskPage.module.css';

/**
 * AskPage.tsx — Ask, a plain chat page that works like claude.ai.
 *
 * Plain English: a sidebar of past chats on the left (a drawer on a phone),
 * and one conversation in a single calm column. A new chat is a warm
 * greeting with the input card centred under it; after the first question
 * the card slides down to the bottom and the conversation fills in above it.
 * Replies stream in word by word, with a Stop button; under each one, the
 * sources it used, Copy, and Retry on the latest. Her last message can be
 * edited and sent again. Pictures and files can be dropped, pasted or
 * attached with the paperclip.
 *
 * Who answers: the box's own Claude login, in an empty room with only web
 * search and the line or two in "About you" — not an exocortex agent, and
 * nothing here is journalled (askturn.py on the server says how).
 *
 * The colours are Ask's own (AskPage.module.css): warm paper with the app's purple accent by
 * day, warm charcoal at night, switching with the app's Light/Dark/Auto.
 *
 * Touches: api.ts (the server, routes/ask.py), Sidebar, Composer, Messages,
 * AskMarkdown, ProfileDialog, routes/ask.tsx and ask.$chatId.tsx (the
 * addresses /ask and /ask/<id>).
 *
 * Prompt that produced it: "the nice text input UI ... function as much like
 * browser Claude as possible ... I also like the pretty UI stuff" — super
 * basic, with only a vague idea of who's asking.
 */

const SIDEBAR_KEY = 'ask.sidebarOpen';

function greeting(name: string, now = new Date()): string {
  const hour = now.getHours();
  const part = hour >= 5 && hour < 12 ? 'Good morning' : hour >= 12 && hour < 17 ? 'Good afternoon' : 'Good evening';
  return name ? `${part}, ${name}` : part;
}

function prefersLessMotion(): boolean {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function AskPage() {
  const params = useParams({ strict: false }) as { chatId?: string };
  const routeChatId = params.chatId ?? null;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const tone = useAskTone();
  const isDesktop = useMediaQuery(DESKTOP_QUERY);

  const [payload, setPayload] = useState<AskChatPayload | null>(null);
  // The chat files are being attached to before the first send — made on
  // the first attach, so an upload has a chat to belong to.
  const [draftChatId, setDraftChatId] = useState<string | null>(null);
  const [text, setText] = useState('');
  const [files, setFiles] = useState<PendingFile[]>([]);
  const [live, setLive] = useState<{ text: string; status: string } | null>(null);
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [profileOpen, setProfileOpen] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [sideOpen, setSideOpen] = useState<boolean>(() => {
    try {
      return localStorage.getItem(SIDEBAR_KEY) !== '0';
    } catch {
      return true;
    }
  });
  const [drawerOpen, setDrawerOpen] = useState(false);

  const scroller = useRef<HTMLDivElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const flipFrom = useRef<number | null>(null);
  const stickToBottom = useRef(true);

  const profile = useQuery({ queryKey: ['ask', 'profile'], queryFn: askApi.profile });
  const chats = useQuery({ queryKey: ['ask', 'chats', searchQuery], queryFn: () => askApi.listChats(searchQuery) });
  const refreshList = useCallback(() => queryClient.invalidateQueries({ queryKey: ['ask', 'chats'] }), [queryClient]);

  // The search box waits for a pause in typing before it asks (a debounce).
  useEffect(() => {
    const timer = window.setTimeout(() => setSearchQuery(search.trim()), 200);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_KEY, sideOpen ? '1' : '0');
    } catch {
      // storage refused — the sidebar just forgets
    }
  }, [sideOpen]);

  // Open the chat the address names. A chat this page has just started (the
  // address catching up after the first send) is already here: no reload.
  useEffect(() => {
    setDrawerOpen(false);
    if (!routeChatId) {
      setPayload(null);
      setLive(null);
      return;
    }
    if (payload?.chat.id === routeChatId) return;
    let cancelled = false;
    setLive(null);
    setProblem(null);
    askApi
      .getChat(routeChatId)
      .then((loaded) => {
        if (cancelled) return;
        stickToBottom.current = true;
        setPayload(loaded);
        setDraftChatId(null);
        setText('');
        setFiles([]);
      })
      .catch(() => {
        if (!cancelled) void navigate({ to: '/ask', replace: true });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeChatId]);

  // Follow a reply while one is being written: words into `live`, and once
  // it's saved, the finished chat read back in its place.
  const runningChat = payload?.chat.running ? payload.chat.id : null;
  useEffect(() => {
    if (!runningChat) return;
    setLive({ text: '', status: '' });
    return followReply(
      runningChat,
      (piece) => {
        if (piece.t === 'text') setLive((now) => ({ text: (now?.text ?? '') + piece.d, status: '' }));
        else if (piece.t === 'status') setLive((now) => ({ text: now?.text ?? '', status: piece.d }));
      },
      () => {
        askApi
          .getChat(runningChat)
          .then((done) => {
            setPayload((now) => (now?.chat.id === runningChat ? done : now));
            setLive(null);
          })
          .catch(() => setLive(null));
        void refreshList();
      },
    );
  }, [runningChat, refreshList]);

  // Keep the newest words in view while they arrive — unless she has
  // scrolled up to read, in which case leave her there.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (box && stickToBottom.current) box.scrollTop = box.scrollHeight;
  }, [payload, live]);

  const messages = payload?.messages ?? [];
  const empty = messages.length === 0;
  const chatId = payload?.chat.id ?? draftChatId;
  const replying = Boolean(payload?.chat.running);
  const currentModel = model ?? payload?.chat.model ?? profile.data?.model ?? 'opus';

  // The input card's slide from the middle to the bottom: where it was is
  // noted just before the page changes shape, and it is moved from there to
  // its new place (a FLIP animation — transform only, 300ms).
  const noteComposerSpot = () => {
    flipFrom.current = dock.current ? dock.current.getBoundingClientRect().top : null;
  };
  useLayoutEffect(() => {
    const element = dock.current;
    const from = flipFrom.current;
    flipFrom.current = null;
    if (!element || from === null || prefersLessMotion()) return;
    const distance = from - element.getBoundingClientRect().top;
    if (Math.abs(distance) < 4) return;
    element.animate([{ transform: `translateY(${distance}px)` }, { transform: 'translateY(0)' }], {
      duration: 300,
      easing: 'cubic-bezier(0.2, 0, 0, 1)',
    });
  }, [empty]);

  const ensureChat = async (): Promise<string> => {
    if (chatId) return chatId;
    const made = await askApi.createChat();
    setDraftChatId(made.chat.id);
    return made.chat.id;
  };

  const addFiles = (picked: File[]) => {
    for (const file of picked) {
      const key = `${Date.now()}-${Math.random()}`;
      const preview = file.type.startsWith('image/') ? URL.createObjectURL(file) : null;
      setFiles((now) => [...now, { key, name: file.name || 'pasted file', preview, uploaded: null, error: null }]);
      void ensureChat()
        .then((id) => askApi.upload(id, file))
        .then((uploaded) => setFiles((now) => now.map((entry) => (entry.key === key ? { ...entry, uploaded } : entry))))
        .catch((error: Error) => setFiles((now) => now.map((entry) => (entry.key === key ? { ...entry, error: error.message } : entry))));
    }
  };

  const send = async () => {
    const question = text.trim();
    const attached = files.flatMap((file) => (file.uploaded ? [file.uploaded] : []));
    if ((!question && !attached.length) || sending || replying) return;
    setSending(true);
    setProblem(null);
    if (empty) noteComposerSpot();
    try {
      const id = await ensureChat();
      const sent = await askApi.send(id, question, attached, currentModel);
      stickToBottom.current = true;
      setPayload(sent);
      setText('');
      for (const file of files) if (file.preview) URL.revokeObjectURL(file.preview);
      setFiles([]);
      setDraftChatId(null);
      if (routeChatId !== id) void navigate({ to: '/ask/$chatId', params: { chatId: id }, replace: !routeChatId });
      void refreshList();
    } catch (error) {
      flipFrom.current = null;
      setProblem((error as Error).message);
    } finally {
      setSending(false);
    }
  };

  const again = async (action: () => Promise<AskChatPayload>) => {
    setProblem(null);
    try {
      stickToBottom.current = true;
      setPayload(await action());
    } catch (error) {
      setProblem((error as Error).message);
    }
  };

  const newChat = () => {
    if (!empty) noteComposerSpot();
    setPayload(null);
    setDraftChatId(null);
    setText('');
    setFiles([]);
    setModel(null);
    setProblem(null);
    setDrawerOpen(false);
    void navigate({ to: '/ask' });
  };

  const removeChat = async (id: string) => {
    await askApi.remove(id);
    void refreshList();
    if (id === payload?.chat.id) newChat();
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files.length) addFiles(Array.from(event.dataTransfer.files));
  };

  const lastUserIndex = messages.map((message) => message.role).lastIndexOf('user');
  const busy = replying || sending;

  const composer = (
    <Composer
      text={text}
      onText={setText}
      files={files}
      onAddFiles={addFiles}
      onRemoveFile={(key) => setFiles((now) => now.filter((file) => file.key !== key))}
      onSend={send}
      onStop={() => payload && void askApi.stop(payload.chat.id)}
      replying={replying}
      model={currentModel}
      models={profile.data?.models ?? ['sonnet', 'opus', 'haiku']}
      onModel={setModel}
      placeholder={empty ? 'How can I help you today?' : 'Reply…'}
      autoFocus
    />
  );

  const sidebar = (
    <Sidebar
      chats={chats.data ?? []}
      activeId={payload?.chat.id ?? null}
      search={search}
      onSearch={setSearch}
      onOpen={(id) => void navigate({ to: '/ask/$chatId', params: { chatId: id } })}
      onNew={newChat}
      onRename={async (id, title) => {
        await askApi.rename(id, title);
        void refreshList();
        setPayload((now) => (now?.chat.id === id ? { ...now, chat: { ...now.chat, title, titled_by_hand: true } } : now));
      }}
      onDelete={removeChat}
      onCollapse={() => (isDesktop ? setSideOpen(false) : setDrawerOpen(false))}
      onProfile={() => setProfileOpen(true)}
    />
  );

  const showSidebar = isDesktop && sideOpen;
  return (
    <div className={styles.ask} data-tone={tone}>
      {showSidebar && sidebar}
      {!isDesktop && (
        <div className={`${styles.drawer} ${drawerOpen ? styles.drawerOpen : ''}`} aria-hidden={!drawerOpen}>
          <div className={styles.drawerShade} onClick={() => setDrawerOpen(false)} />
          {drawerOpen && sidebar}
        </div>
      )}
      <div
        className={styles.main}
        onDragOver={(event) => {
          if (Array.from(event.dataTransfer.types).includes('Files')) {
            event.preventDefault();
            setDragging(true);
          }
        }}
        onDragLeave={(event) => {
          if (event.currentTarget === event.target) setDragging(false);
        }}
        onDrop={onDrop}
      >
        {(!showSidebar || !empty) && (
          <header className={styles.topBar}>
            {!showSidebar && (
              <button type="button" className={styles.iconButton} onClick={() => (isDesktop ? setSideOpen(true) : setDrawerOpen(true))} aria-label="Show chats">
                <SidebarIcon />
              </button>
            )}
            <span className={styles.topTitle}>{payload?.chat.title ?? ''}</span>
            {!showSidebar && (
              <button type="button" className={styles.iconButton} onClick={newChat} aria-label="New chat">
                <PlusIcon />
              </button>
            )}
          </header>
        )}

        {empty ? (
          <div className={styles.stage}>
            <h1 className={styles.greeting}>{greeting(profile.data?.name ?? '')}</h1>
            <div ref={dock} className={styles.dockCentered}>
              {composer}
              {problem && <p className={styles.problem}>{problem}</p>}
            </div>
          </div>
        ) : (
          <>
            <div
              ref={scroller}
              className={styles.thread}
              onScroll={(event) => {
                const box = event.currentTarget;
                stickToBottom.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
              }}
            >
              <div className={styles.column}>
                {messages.map((message, index) =>
                  message.role === 'user' ? (
                    <UserMessage
                      key={message.id}
                      chatId={payload!.chat.id}
                      message={message}
                      editable={index === lastUserIndex}
                      busy={busy}
                      onEdit={(edited) => void again(() => askApi.edit(payload!.chat.id, edited))}
                    />
                  ) : (
                    <AssistantMessage
                      key={message.id}
                      message={message}
                      live={message.status === 'pending' ? live : null}
                      latest={index === messages.length - 1}
                      busy={busy}
                      onRetry={() => void again(() => askApi.retry(payload!.chat.id))}
                    />
                  ),
                )}
              </div>
            </div>
            <div ref={dock} className={styles.dock}>
              <div className={styles.dockColumn}>
                {problem && <p className={styles.problem}>{problem}</p>}
                {composer}
              </div>
            </div>
          </>
        )}
        {dragging && <div className={styles.dropOverlay}>Drop files to attach them</div>}
      </div>
      {profileOpen && profile.data && (
        <ProfileDialog
          profile={profile.data}
          onClose={() => setProfileOpen(false)}
          onSave={async (changes) => {
            const saved: AskProfile = await askApi.saveProfile(changes);
            queryClient.setQueryData(['ask', 'profile'], saved);
          }}
        />
      )}
    </div>
  );
}
