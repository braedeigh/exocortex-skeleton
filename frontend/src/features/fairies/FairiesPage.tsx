/**
 * FairiesPage.tsx — the page at /fairies: the glass, and what it is showing.
 *
 * It opens on the host fairy (HostFairy.tsx): the app itself, given a body,
 * holding the glass in her lap. Tapping her goes into the meadow; "Out"
 * comes back to her.
 *
 * Inside the meadow, three parts:
 *
 *   the glass      ClearingGlass.tsx, the living drawing
 *   the card       tap a fairy and its card opens under the glass: what it
 *                  is for, how awake it is and why, when it was last called
 *                  and in which conversation, its last four weeks
 *   the roll       everyone in the cast, most recently called first, and a
 *                  "how to read it" card that states every rule the drawing
 *                  follows
 *
 * "Roots up" turns the inside of the glass over, and remembers it.
 *
 * It updates itself: the cast is asked for again every minute, and the sky
 * is redrawn every minute from the clock. Nothing on this page writes.
 *
 * Display mode (the button, or /fairies?display=1) shows the glass alone on
 * a dark screen, for leaving up somewhere: it asks the browser for the full
 * screen and to keep the screen awake, and carries on without either if the
 * browser says no.
 *
 * Touches: api.ts (the one call), fairyLife.ts (the rules, shared with the
 * drawing so the words here can't disagree with it).
 *
 * Prompt: "I want you to create a self updating fairy persona visual that I
 * can look into or display when I want somewhere."
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getFairyCast, type Fairy } from './api';
import { ClearingGlass } from './ClearingGlass';
import { HostFairy, hostMood } from './HostFairy';
import { PLAIN_HUE, ago, wakeOf } from './fairyLife';
import styles from './FairiesPage.module.css';

const REFRESH_MS = 60_000;
const LEGEND_KEY = 'fairies.legendOpen';
const FLIP_KEY = 'fairies.rootsUp';

/** True when the device asks for less motion; follows the setting live. */
function useStill(): boolean {
  const [still, setStill] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setStill(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  return still;
}

/** The clock, ticking once a minute — often enough to move a sun. */
function useMinuteClock(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

function longDate(stamp: string | null): string {
  if (!stamp) return '';
  return new Date(stamp).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/** One fairy's card: who it is, how it is, and the record behind both. */
function FairyCard({ fairy, onClose }: { fairy: Fairy; onClose: () => void }) {
  const wake = wakeOf(fairy.hours_ago, fairy.retired);
  const busiest = Math.max(1, ...fairy.days);
  return (
    <section className={styles.card} style={{ borderColor: fairy.hue || PLAIN_HUE }}>
      <header className={styles.cardHead}>
        <span className={styles.dot} style={{ background: fairy.hue || PLAIN_HUE }} />
        <h2 className={styles.cardName}>{fairy.name}</h2>
        <span className={styles.state}>{wake.words}</span>
        <button type="button" className={styles.close} onClick={onClose} aria-label="Close card">
          ×
        </button>
      </header>
      {fairy.line ? <p className={styles.line}>“{fairy.line}”</p> : null}
      <p className={styles.role}>{fairy.role}</p>
      <dl className={styles.facts}>
        <div>
          <dt>Last called</dt>
          <dd>
            {fairy.hours_ago === null ? 'never' : `${ago(fairy.hours_ago)} · ${longDate(fairy.last_at)}`}
            {fairy.last_conv ? (
              <>
                {' '}
                in{' '}
                <a className={styles.link} href={`/observatory/session?conv=${encodeURIComponent(fairy.last_conv.id)}`}>
                  {fairy.last_conv.title || fairy.last_conv.id}
                </a>
              </>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Called</dt>
          <dd>
            {fairy.visits} {fairy.visits === 1 ? 'time' : 'times'}
            {fairy.first_at ? ` since ${longDate(fairy.first_at)}` : ''}
          </dd>
        </div>
        <div>
          <dt>Its file</dt>
          <dd>
            /{fairy.key} · {fairy.words.toLocaleString()} words · last rewritten {longDate(fairy.recut_at)}
          </dd>
        </div>
      </dl>
      <div className={styles.weeks} aria-label="Calls per day, last four weeks">
        {fairy.days.map((count, index) => (
          <span
            key={index}
            className={styles.dayBar}
            title={`${count} on day ${index + 1} of 28`}
            style={{ height: `${count ? 22 + 78 * (count / busiest) : 6}%`, background: count ? fairy.hue || PLAIN_HUE : undefined }}
          />
        ))}
      </div>
      <p className={styles.caption}>Last four weeks, oldest on the left, today on the right.</p>
    </section>
  );
}

function Legend() {
  const [open, setOpen] = useState(() => localStorage.getItem(LEGEND_KEY) === '1');
  const toggle = () => {
    localStorage.setItem(LEGEND_KEY, open ? '0' : '1');
    setOpen(!open);
  };
  return (
    <section className={styles.card}>
      <button type="button" className={styles.legendToggle} onClick={toggle} aria-expanded={open}>
        <span className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`}>›</span>
        How to read it
      </button>
      {open ? (
        <ul className={styles.legend}>
          <li>
            <b>The host fairy</b> outside is the app itself: her eyes are open while any agent has used a tool in the
            last fifteen minutes, her wings are brighter on a busier day, and her crown has one light per fairy, as
            bright as that fairy is awake.
          </li>
          <li>
            <b>Glow</b> is how recently a fairy was called: here now (last twenty minutes, with an opening ring), awake
            (today), drowsy (this week), dozing (this month), asleep (longer). An asleep fairy holds still and loses
            colour.
          </li>
          <li>
            <b>Size</b> is how many times it has been called, ever. It grows quickly at first and then slowly.
          </li>
          <li>
            <b>Threads and beams</b> run from the machine to each fairy. A bright dot travels along the ones called
            today.
          </li>
          <li>
            <b>The sun</b> crosses the sky at the real fraction of today's daylight; the moon takes the same path at
            night (it is a clock — it does not know the real moon's phase). The sunflower leans toward the sun and
            turns back east overnight.
          </li>
          <li>
            <b>The beads on the rim</b> are the last 28 days in four sevens, today circled. A bead is brighter the
            more calls the cast answered that day. The Keeper is left out of the beads: its session opens by itself
            every day.
          </li>
          <li>
            <b>The pond</b> ripples when the journal has been written in today: one ring per three cards, up to six.
          </li>
          <li>
            <b>The machine</b> beats faster the more tool calls the agents have made today.
          </li>
          <li>
            <b>The net</b> joins the stars at night, and the machine's mast sends a signal up into it. Scenery, apart
            from following the hour.
          </li>
          <li>
            <b>The motes</b> are the meadow's breath: by day they sink from the leaves into the soil, by night they
            rise back out.
          </li>
          <li>
            <b>The worm</b> travels the soil when the journal has been written in today, and lies curled up when it
            hasn't.
          </li>
          <li>
            <b>The crickets</b> come out at night, one for each night-crew cricket switched on. <b>The mushrooms</b>{' '}
            by the thistle are the things set down in the shed, one each; they glow after dark.
          </li>
          <li>
            <b>The grazer</b> is a rare visitor on a timetable nobody set, worked out from the date and the hour
            (about one hour in three). It walks across in four minutes. For an hour and a half after, the patch it
            grazed lies flat, then grows back taller and greener, then settles.
          </li>
          <li>
            <b>Roots up</b> turns the glass over. A soft <b>light</b> follows your finger and goes out when you lift
            it.
          </li>
          <li>
            <b>The birds</b> round the feather are its calls in the last four weeks, up to five.
          </li>
          <li>
            A <b>new persona file</b> appears here by itself as a plain light, until it is given a form in the data
            folder's <code>fairy_cast.json</code>. The shrub, the waterweed by the pond, the grass and the stars are scenery.
          </li>
        </ul>
      ) : null}
    </section>
  );
}

export function FairiesPage() {
  const { data: cast, error } = useQuery({
    queryKey: ['fairyCast'],
    queryFn: ({ signal }) => getFairyCast(signal),
    refetchInterval: REFRESH_MS,
    refetchIntervalInBackground: false,
  });
  const now = useMinuteClock();
  const still = useStill();
  const [selected, setSelected] = useState<string | null>(null);
  // Which side of the glass we are on: out with the host fairy, or in the meadow.
  const [inside, setInside] = useState(false);
  const [display, setDisplay] = useState(() => new URLSearchParams(window.location.search).get('display') === '1');
  const stage = useRef<HTMLDivElement>(null);
  // Roots up: the glass turned over. Remembered on this device.
  const [flipped, setFlipped] = useState(() => localStorage.getItem(FLIP_KEY) === '1');
  const flip = () => {
    localStorage.setItem(FLIP_KEY, flipped ? '0' : '1');
    setFlipped(!flipped);
  };

  // Display mode: ask for the full screen and for the screen to stay awake.
  // Both are favours the browser may refuse; the glass shows either way.
  useEffect(() => {
    if (!display) return;
    let lock: { release: () => Promise<void> } | null = null;
    const wakeLock = (navigator as Navigator & { wakeLock?: { request: (kind: 'screen') => Promise<{ release: () => Promise<void> }> } }).wakeLock;
    wakeLock?.request('screen').then((held) => { lock = held; }).catch(() => {});
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setDisplay(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      lock?.release().catch(() => {});
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    };
  }, [display]);

  const enterDisplay = useCallback(() => {
    setDisplay(true);
    // Asked for inside the tap itself, which is the only time a browser grants it.
    document.documentElement.requestFullscreen?.().catch(() => {});
  }, []);

  const roll = useMemo(
    () => [...(cast?.fairies ?? [])].sort((a, b) => (a.hours_ago ?? Infinity) - (b.hours_ago ?? Infinity)),
    [cast],
  );
  const chosen = cast?.fairies.find((fairy) => fairy.key === selected) ?? null;

  if (error) return <p className={styles.note}>The cast couldn't be read: {String((error as Error).message)}</p>;
  if (!cast) return <p className={styles.note}>Looking in…</p>;
  if (cast.fairies.length === 0) {
    return (
      <p className={styles.note}>
        No personas found. A command file joins the cast when its words open with “You are now **Name**”.
      </p>
    );
  }

  const glass = (
    <ClearingGlass cast={cast} now={now} selected={selected} onSelect={setSelected} showNames={inside && (!display || selected !== null)} still={still} flipped={flipped} />
  );
  const mood = hostMood(cast.ground);
  const host = <HostFairy cast={cast} glass={glass} onEnter={() => setInside(true)} still={still} />;

  if (display) {
    return (
      <div className={styles.display} ref={stage}>
        {inside ? <div className={`${styles.displayGlass} ${styles.arrive}`}>{glass}</div> : <div className={styles.displayHost}>{host}</div>}
        {inside ? (
          <button type="button" className={styles.displayOut} onClick={() => { setInside(false); setSelected(null); }} aria-label="Back out to the host fairy">
            ‹
          </button>
        ) : null}
        {inside && chosen ? (
          <p className={styles.displayCaption}>
            <b>{chosen.name}</b> · {wakeOf(chosen.hours_ago, chosen.retired).words}
            {chosen.hours_ago !== null ? ` · called ${ago(chosen.hours_ago)}` : ''}
          </p>
        ) : null}
        <button type="button" className={styles.displayFlip} hidden={!inside} onClick={flip} aria-pressed={flipped} aria-label="Turn the glass over, roots up">
          ⇅
        </button>
        <button type="button" className={styles.displayClose} onClick={() => setDisplay(false)} aria-label="Leave display mode">
          ×
        </button>
      </div>
    );
  }

  // Out with the host fairy: her, a line on how she is, and the way in.
  if (!inside) {
    return (
      <div className={styles.page}>
        <header className={styles.head}>
          <h1 className={styles.title}>{cast.host.name}</h1>
          <button type="button" className={styles.button} onClick={enterDisplay}>
            Display
          </button>
        </header>
        <div className={styles.hostWrap}>{host}</div>
        <p className={styles.hostWords}>
          {mood.words}. <span className={styles.hostHint}>Tap her to go into {cast.title}.</span>
        </p>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.head}>
        <button type="button" className={styles.button} onClick={() => { setInside(false); setSelected(null); }} aria-label="Back out to the host fairy">
          ‹ Out
        </button>
        <h1 className={styles.title}>{cast.title}</h1>
        <div className={styles.headButtons}>
          <button type="button" className={styles.button} onClick={flip} aria-pressed={flipped}>
            {flipped ? 'Roots down' : 'Roots up'}
          </button>
          <button type="button" className={styles.button} onClick={enterDisplay}>
            Display
          </button>
        </div>
      </header>
      <div className={`${styles.glassWrap} ${styles.arrive}`}>{glass}</div>
      {chosen ? <FairyCard fairy={chosen} onClose={() => setSelected(null)} /> : null}
      <section className={styles.card}>
        <ul className={styles.roll}>
          {roll.map((fairy) => (
            <li key={fairy.key}>
              <button type="button" className={`${styles.rollRow} ${selected === fairy.key ? styles.rollRowChosen : ''}`} onClick={() => setSelected(selected === fairy.key ? null : fairy.key)}>
                <span className={styles.dot} style={{ background: fairy.hue || PLAIN_HUE }} />
                <span className={styles.rollName}>{fairy.name}</span>
                <span className={styles.rollState}>{wakeOf(fairy.hours_ago, fairy.retired).words}</span>
                <span className={styles.rollWhen}>{ago(fairy.hours_ago)}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <Legend />
    </div>
  );
}
