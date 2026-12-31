/**
 * EarPage.tsx — the ear on her phone. One big button: hold it while you
 * talk and letting go sends, or switch to "Always on" and it listens like
 * the ear in the room — pauses are fine, "send it" sends, a minute of quiet
 * saves. Above the button: who the words go to (the journal, or a mode like
 * House, by tapping it or by its wake phrase). Below it: what was sent, how
 * it went, and what came back, read aloud unless that's switched off.
 *
 * It touches
 *   micCapture.ts   the microphone as 16 kHz sound, and the cutter that finds
 *                   her pauses when always on
 *   earLogic.ts     who she's talking to and when an entry is done (pure)
 *   earApi.ts       routes/ear_phone.py: hear the sound, send the entry,
 *                   wait for the reply, take an entry back
 *
 * Talking to the journal, an "Off the record" switch shows: on, the Keeper
 * still hears and answers, but neither her words nor its reply go in the
 * journal — the same as the Keeper chat's own switch. It starts off each
 * time the page opens, so a private stretch never carries over unnoticed.
 *
 * Replies are read with the phone's own voice (speechSynthesis), and the
 * ear is deaf while it speaks so it never hears itself.
 *
 * Prompt that produced this (technical part): "an ear page for my phone, or
 * a button I can press … listening to me and always on OR with a button I
 * press and hold and then it sends when I stop pressing it. Either option
 * available. It lets me access the journal, the spark, the house, whatever,
 * the same as the ear is being wired up."
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import styles from './EarPage.module.css';
import { deleteEntry, getSetup, hearSound, pollReply, sendEntry } from './earApi';
import type { EarSetup, Pending } from './earApi';
import {
  choose,
  heardHold,
  heardOpen,
  initialEar,
  listeningForMode,
  replyDone,
  sendNow,
  tick,
} from './earLogic';
import type { EarState, Heard, Send, Step } from './earLogic';
import { Cutter, Mic, toPcm16 } from './micCapture';

type How = 'hold' | 'open';
type Status = 'sending' | 'thinking' | 'answered' | 'saved' | 'failed' | 'dropped';

interface Entry {
  key: number;
  text: string;
  kind: string;
  status: Status;
  card: string | null;
  reply: string;
  offRecord?: boolean;
}

const HOW_KEY = 'ear.how';
const ALOUD_KEY = 'ear.aloud';
const HOLD_TAIL_MS = 250;        // keep listening a moment after she lets go, so the last word isn't cut
const SHORTEST_HOLD_SECONDS = 0.35;
const REPLY_POLL_MS = 1500;
const REPLY_GIVE_UP_SECONDS = 5 * 60;   // the Keeper's; a mode brings its own `wait`

const clock = () => performance.now() / 1000;

export function EarPage() {
  const [setup, setSetup] = useState<EarSetup | null>(null);
  const [how, setHow] = useState<How>(() => (localStorage.getItem(HOW_KEY) === 'open' ? 'open' : 'hold'));
  const [aloud, setAloud] = useState(() => localStorage.getItem(ALOUD_KEY) !== '0');
  const [view, setView] = useState<EarState>(initialEar);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [holding, setHolding] = useState(false);
  const [listening, setListening] = useState(false);
  const [hearing, setHearing] = useState(0);
  const [notice, setNotice] = useState('');
  const [problem, setProblem] = useState('');
  const [offRecord, setOffRecord] = useState(false);

  // The loop's state lives in refs: the microphone calls in many times a
  // second, outside React, and must always see the latest of each.
  const logic = useRef<EarState>(initialEar);
  const setupRef = useRef<EarSetup | null>(null);
  const howRef = useRef<How>(how);
  const aloudRef = useRef(aloud);
  const offRecordRef = useRef(offRecord);
  const mic = useRef(new Mic());
  const cutter = useRef(new Cutter());
  const holdingRef = useRef(false);
  const holdChunks = useRef<Float32Array[]>([]);
  const holdStarted = useRef(0);
  const listeningRef = useRef(false);
  const deaf = useRef(false);
  const awaitingMode = useRef(0);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const entryKey = useRef(0);
  const ring = useRef<HTMLDivElement>(null);
  const wakeLock = useRef<{ release: () => Promise<void> } | null>(null);

  useEffect(() => { howRef.current = how; localStorage.setItem(HOW_KEY, how); }, [how]);
  useEffect(() => { offRecordRef.current = offRecord; }, [offRecord]);
  useEffect(() => { aloudRef.current = aloud; localStorage.setItem(ALOUD_KEY, aloud ? '1' : '0'); }, [aloud]);

  // Load the modes and timings; this also starts the hearing warming up.
  useEffect(() => {
    getSetup()
      .then((loaded) => { setupRef.current = loaded; setSetup(loaded); })
      .catch((error) => setProblem(`Couldn't reach the ear: ${error.message}`));
  }, []);

  const modes = setup?.modes ?? [];
  const labelOf = useCallback(
    (kind: string | null) =>
      kind === null || kind === 'note' ? 'Journal'
        : kind === 'command' ? 'Hey exo'
        : (setupRef.current?.modes.find((m) => m.kind === kind)?.label ?? kind),
    [],
  );

  const changeEntry = (key: number, change: Partial<Entry>) =>
    setEntries((all) => all.map((entry) => (entry.key === key ? { ...entry, ...change } : entry)));

  // Read a reply out in the phone's voice. The ear is deaf meanwhile.
  const speak = useCallback((text: string): Promise<void> => {
    if (!aloudRef.current || !text || !('speechSynthesis' in window)) return Promise.resolve();
    return new Promise((resolve) => {
      deaf.current = true;
      cutter.current.reset();
      const utterance = new SpeechSynthesisUtterance(text);
      const finish = () => { deaf.current = false; resolve(); };
      utterance.onend = finish;
      utterance.onerror = finish;
      window.speechSynthesis.speak(utterance);
    });
  }, []);

  // A mode's reply is done (read out, shown, or failed): start its follow-up.
  const modeReplyFinished = useCallback(() => {
    awaitingMode.current = Math.max(0, awaitingMode.current - 1);
    logic.current = replyDone(logic.current, clock(), setupRef.current?.modes ?? []);
    setView(logic.current);
  }, []);

  // Wait for a reply the server is still making. Gives up after the mode's
  // own wait (Spark's is ten minutes), or five minutes for the Keeper; null
  // then, so the entry can say where the answer will turn up.
  const awaitReply = useCallback(async (pending: Pending, waitSeconds: number) => {
    const gaveUpAt = Date.now() + waitSeconds * 1000;
    while (Date.now() < gaveUpAt) {
      await new Promise((resolve) => setTimeout(resolve, REPLY_POLL_MS));
      try {
        const answer = await pollReply(pending);
        if (answer.done) return { reply: answer.reply ?? '', leave: Boolean(answer.leave) };
      } catch {
        // A dropped poll on a phone connection: try again next round.
      }
    }
    return null;
  }, []);

  // Send one finished entry and see it through to its reply.
  const send = useCallback(async (entry: Send) => {
    const key = ++entryKey.current;
    const mode = (setupRef.current?.modes ?? []).find((m) => m.kind === entry.kind);
    if (mode) awaitingMode.current += 1;
    // Off the record is the journal's switch: a mode's entries never go in the journal anyway.
    const offTheRecord = !mode && offRecordRef.current;
    setEntries((all) => [{ key, text: entry.text, kind: entry.kind, status: 'sending', card: null, reply: '', offRecord: offTheRecord } as Entry, ...all].slice(0, 30));
    try {
      const answer = await sendEntry(entry, !offTheRecord);
      changeEntry(key, { card: answer.id });
      let reply = answer.reply || '';
      let leave = false;
      if (answer.pending) {
        changeEntry(key, { status: 'thinking' });
        const waited = await awaitReply(answer.pending, mode?.wait ?? REPLY_GIVE_UP_SECONDS);
        if (waited === null) {
          const where = mode?.stays ? `${mode.label} is still on it. The answer will be in its chat.`
            : mode ? `${mode.label} didn't answer in time.`
            : 'The Keeper is still thinking. The answer will be in the journal.';
          changeEntry(key, { status: 'failed', reply: where });
          return;
        }
        ({ reply, leave } = waited);
      }
      if (entry.closedBy === 'silence' && !reply) {
        changeEntry(key, { status: 'saved' });
      } else {
        changeEntry(key, { status: 'answered', reply });
        // An entry closed by quiet gets its reply shown, not read out.
        if (entry.closedBy !== 'silence') await speak(reply);
      }
      // The fairy heard she wants the journal back: go, once it has spoken.
      if (leave && mode && logic.current.mode === mode.kind) {
        logic.current = choose(logic.current, null, clock()).state;
        setView(logic.current);
        setNotice('Back to the journal.');
      }
    } catch (error) {
      changeEntry(key, { status: 'failed', reply: (error as Error).message });
    } finally {
      if (mode) modeReplyFinished();
    }
  }, [awaitReply, modeReplyFinished, speak]);

  // Act on what the ear's logic decided: send, say, or show.
  const apply = useCallback((step: Step) => {
    logic.current = step.state;
    setView(step.state);
    for (const event of step.events) {
      if (event.type === 'send') void send(event.send);
      else if (event.type === 'notice') setNotice(event.text);
      else if (event.type === 'entered') setNotice(`Talking to ${labelOf(event.mode)}.`);
      else if (event.type === 'left') setNotice('Back to the journal.');
      else if (event.type === 'dropped') {
        const key = ++entryKey.current;
        setEntries((all) => [{ key, text: event.text, kind: event.mode, status: 'dropped' as Status, card: null, reply: '' } as Entry, ...all].slice(0, 30));
      }
    }
  }, [labelOf, send]);

  // Hear a stretch of sound, one at a time and in order, and feed the words in.
  const hear = useCallback((chunks: Float32Array[], as: How) => {
    setHearing((n) => n + 1);
    chain.current = chain.current.then(async () => {
      try {
        const heard: Heard = await hearSound(toPcm16(chunks));
        const modesNow = setupRef.current?.modes ?? [];
        apply(as === 'hold'
          ? heardHold(logic.current, heard, clock(), modesNow)
          : heardOpen(logic.current, heard, clock(), modesNow));
        setProblem('');
      } catch (error) {
        setProblem(`Couldn't hear that: ${(error as Error).message}`);
      } finally {
        setHearing((n) => n - 1);
      }
    });
  }, [apply]);

  // The microphone's sound: into the held press, or through the cutter.
  useEffect(() => {
    const microphone = mic.current;
    let levelFrame = 0;
    let level = 0;
    microphone.onSound = (samples) => {
      let sum = 0;
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
      level = Math.sqrt(sum / Math.max(1, samples.length));
      if (!levelFrame) {
        levelFrame = requestAnimationFrame(() => {
          levelFrame = 0;
          const active = holdingRef.current || (listeningRef.current && !deaf.current);
          if (ring.current) ring.current.style.transform = `scale(${1 + (active ? Math.min(0.35, level * 6) : 0)})`;
        });
      }
      if (howRef.current === 'hold') {
        if (holdingRef.current) holdChunks.current.push(samples);
        return;
      }
      if (!listeningRef.current || deaf.current) return;
      for (const utterance of cutter.current.push(samples)) hear(utterance, 'open');
    };
    return () => { microphone.onSound = () => {}; };
  }, [hear]);

  // About once a second: has quiet closed an entry, or ended a mode?
  useEffect(() => {
    const timer = window.setInterval(() => {
      const timeout = setupRef.current?.draft_timeout ?? 60;
      const step = tick(logic.current, clock(), timeout, awaitingMode.current > 0, setupRef.current?.modes ?? []);
      if (step.events.length || step.state !== logic.current) apply(step);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [apply]);

  // Let the microphone go when the page is hidden or left.
  const stopListening = useCallback(() => {
    listeningRef.current = false;
    setListening(false);
    cutter.current.reset();
    void wakeLock.current?.release().catch(() => {});
    wakeLock.current = null;
  }, []);
  useEffect(() => {
    const microphone = mic.current;
    const hidden = () => {
      if (document.visibilityState === 'hidden') { stopListening(); microphone.close(); }
    };
    document.addEventListener('visibilitychange', hidden);
    return () => { document.removeEventListener('visibilitychange', hidden); stopListening(); microphone.close(); };
  }, [stopListening]);

  // iOS only lets the voice speak after a tap has started it once.
  const unlockVoice = () => {
    if ('speechSynthesis' in window && !window.speechSynthesis.speaking) {
      window.speechSynthesis.speak(new SpeechSynthesisUtterance(''));
    }
  };

  const openMic = async (): Promise<boolean> => {
    try {
      await mic.current.open();
      return true;
    } catch (error) {
      setProblem(`The microphone isn't available: ${(error as Error).message}`);
      return false;
    }
  };

  // Hold to talk: the press starts the stretch, letting go sends it.
  const pressStart = async (event: React.PointerEvent) => {
    event.preventDefault();
    (event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId);
    unlockVoice();
    window.speechSynthesis?.cancel();
    deaf.current = false;
    holdChunks.current = [];
    holdStarted.current = clock();
    holdingRef.current = true;
    setHolding(true);
    setNotice('');
    navigator.vibrate?.(10);
    if (!(await openMic())) { holdingRef.current = false; setHolding(false); }
  };
  const pressEnd = () => {
    if (!holdingRef.current) return;
    setHolding(false);
    const heldFor = clock() - holdStarted.current;
    window.setTimeout(() => {
      holdingRef.current = false;
      const chunks = holdChunks.current;
      holdChunks.current = [];
      if (heldFor < SHORTEST_HOLD_SECONDS || !chunks.length) {
        setNotice('Hold the button down while you talk.');
        return;
      }
      hear(chunks, 'hold');
    }, HOLD_TAIL_MS);
  };

  // Always on: one tap starts listening, another stops it.
  const toggleListening = async () => {
    unlockVoice();
    if (listeningRef.current) { stopListening(); setNotice('Stopped listening.'); return; }
    if (!(await openMic())) return;
    cutter.current.reset();
    listeningRef.current = true;
    setListening(true);
    setNotice('');
    // Keep the screen on while it listens: a locked phone can't hear.
    try {
      const nav = navigator as Navigator & { wakeLock?: { request: (type: 'screen') => Promise<{ release: () => Promise<void> }> } };
      wakeLock.current = (await nav.wakeLock?.request('screen')) ?? null;
    } catch {
      wakeLock.current = null;
    }
  };

  const switchHow = (next: How) => {
    if (next === how) return;
    if (next === 'hold') stopListening();
    setHow(next);
  };

  const remove = async (entry: Entry) => {
    if (!entry.card || !window.confirm('Take this entry back out of the journal?')) return;
    try {
      await deleteEntry(entry.card);
      setEntries((all) => all.filter((e) => e.key !== entry.key));
    } catch (error) {
      setProblem(`Couldn't take it out: ${(error as Error).message}`);
    }
  };

  const target = listeningForMode(view, modes) ? view.mode : null;
  // Who the button says it's talking to; off the record shows on it too.
  const talkingTo = target === null && offRecord ? 'the Keeper, off the record' : labelOf(target);
  const gathering = (target ? view.modeDraft : view.draft).join(' ');
  const statusWords: Record<Status, string> = {
    sending: 'Sending…', thinking: 'Thinking…', answered: '', saved: 'Saved', failed: 'Not sent', dropped: 'Not sent (left in silence)',
  };

  return (
    <div className={styles.page}>
      <div className={styles.who} role="radiogroup" aria-label="Who you're talking to">
        <button type="button" role="radio" aria-checked={target === null}
          className={`${styles.chip} ${target === null ? styles.chipOn : ''}`}
          onClick={() => apply(choose(logic.current, null, clock()))}>Journal</button>
        {modes.map((mode) => (
          <button key={mode.kind} type="button" role="radio" aria-checked={target === mode.kind}
            className={`${styles.chip} ${target === mode.kind ? styles.chipOn : ''}`}
            onClick={() => apply(choose(logic.current, mode.kind, clock()))}>{mode.label}</button>
        ))}
      </div>

      <div className={styles.stage}>
        <div ref={ring} className={`${styles.ring} ${holding || listening ? styles.ringOn : ''}`} />
        {how === 'hold' ? (
          <button type="button"
            className={`${styles.talk} ${holding ? styles.talkOn : ''}`}
            onPointerDown={pressStart} onPointerUp={pressEnd} onPointerCancel={pressEnd}
            onContextMenu={(event) => event.preventDefault()}>
            {holding ? 'Listening…' : 'Hold to talk'}
            <span className={styles.talkTo}>to {talkingTo}</span>
          </button>
        ) : (
          <button type="button" className={`${styles.talk} ${listening ? styles.talkOn : ''}`} onClick={toggleListening}>
            {listening ? 'Listening' : 'Start listening'}
            <span className={styles.talkTo}>{listening ? 'tap to stop' : `to ${talkingTo}`}</span>
          </button>
        )}
      </div>

      <div className={styles.line} aria-live="polite">
        {hearing > 0 ? 'Hearing…' : notice}
        {problem && <div className={styles.problem}>{problem}</div>}
        {setup && !setup.hearing_ready && !problem && hearing === 0 && !notice && (
          <div className={styles.hint}>The hearing is waking up; the first one can take a little longer.</div>
        )}
      </div>

      {how === 'open' && gathering && (
        <div className={styles.gathering}>
          <div className={styles.gatheringHead}>To {labelOf(target)}, so far</div>
          <p className={styles.gatheringText}>{gathering}</p>
          <button type="button" className={styles.sendNow} onClick={() => apply(sendNow(logic.current, modes))}>Send it</button>
        </div>
      )}

      <div className={styles.switches}>
        <div className={styles.segmented} role="radiogroup" aria-label="How to talk">
          <button type="button" role="radio" aria-checked={how === 'hold'}
            className={`${styles.segment} ${how === 'hold' ? styles.segmentOn : ''}`} onClick={() => switchHow('hold')}>Hold to talk</button>
          <button type="button" role="radio" aria-checked={how === 'open'}
            className={`${styles.segment} ${how === 'open' ? styles.segmentOn : ''}`} onClick={() => switchHow('open')}>Always on</button>
        </div>
        {target === null && (
          <button type="button" aria-pressed={offRecord}
            className={`${styles.offRecord} ${offRecord ? styles.offRecordOn : ''}`}
            onClick={() => setOffRecord((on) => !on)}>
            {offRecord ? 'Off the record — not saved to the journal' : 'Off the record'}
          </button>
        )}
        <label className={styles.toggle}>
          <input type="checkbox" checked={aloud} onChange={(event) => setAloud(event.target.checked)} />
          Read replies aloud
        </label>
      </div>

      <ul className={styles.entries}>
        {entries.map((entry) => (
          <li key={entry.key} className={`${styles.entry} ${entry.status === 'failed' || entry.status === 'dropped' ? styles.entryOff : ''}`}>
            <div className={styles.entryHead}>
              <span className={styles.entryKind}>{labelOf(entry.kind)}{entry.offRecord ? ' · off the record' : ''}</span>
              <span className={styles.entryStatus}>{statusWords[entry.status]}</span>
              {entry.card && (
                <button type="button" className={styles.remove} aria-label="Take this entry out of the journal"
                  onClick={() => remove(entry)}>×</button>
              )}
            </div>
            <p className={styles.entryText}>{entry.text}</p>
            {entry.reply && <p className={styles.entryReply}>{entry.reply}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}
