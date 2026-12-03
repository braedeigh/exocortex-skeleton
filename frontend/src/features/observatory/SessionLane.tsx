import { useNavigate } from '@tanstack/react-router';
import { type SessionMeta } from './api';
import { orchestraRows, type OrchestraRow } from './orchestra';
import { ApprovalCard, AwaitingCard, SessionCard } from './SessionCard';
import { planSummary } from './sessionFilters';
import { LaneHead, useLaneOpen } from './LaneHead';
import { SwarmCard } from './SwarmCard';
import { RoomMap } from './RoomMap';
import { shownSwarms, useClosedSwarmsShown, useRoomView, useSwarms } from './swarmApi';
import { DoneDrawer } from './DoneDrawer';
import { NotebookCards } from '../notebooks/NotebookCard';
import {
  foldsIntoDone,
  orderRoom,
  sessionPlace,
  swarmPlace,
  swarmView,
  unreadDone,
  type RoomPlace,
  type SwarmView,
} from './roomOrder';
import type { TerrainData } from '../terrain/api';
import styles from './SessionLane.module.css';

/**
 * SessionLane — one room of the Observatory (Personal, Coding, or the Keeper's
 * slot): the title line, the collapse, the urgency ordering, and the way back
 * through the room's past. The cards themselves live in SessionCard.tsx (split
 * 08-03 — three renderers and seven per-row state maps had grown inline here).
 *
 * WHY THIS EXISTS (her 07-27 call). The page used to render every session
 * twice: once in "My sessions" (the whole roster) and again in a live section
 * that was just a `running || awaiting` filter over that same roster, in two
 * different visual languages. So there was no way to say where anything
 * *lived*. Now a session BELONGS to a lane, exclusively, and stays put whether
 * or not it happens to be working.
 *
 * The move that made it collapse: LIVE IS A STATE THE CARD WEARS, not a
 * section it migrates into. One card renders idle, breathing, waiting, and
 * blocked — so every room shows the files its sessions are touching, which the
 * old split couldn't do at all.
 *
 * QUIET-UNTIL-ACTIVE, LOUD-WHEN-WAITING (Sunflower): a resting lane is still;
 * working cards breathe violet; cards that need her glow orange and float to
 * the top with the ask in her face — a request she has to walk past can't be a
 * whisper, or the queue becomes a graveyard (Terra).
 *
 * EACH ROOM STARTS ITS OWN. The title line carries a '+' at its far end, so a
 * new session is made IN the room she tapped rather than made somewhere and
 * assigned a room afterwards. LaneHead owns the button; this only says which
 * room it means. The Keeper has no title line, so it has no '+'.
 *
 * COLLAPSIBLE (her 08-03 ask). Rooms of cards make a long page on a phone,
 * so each one shuts to its title line and remembers that. The census stays on
 * the HEADER, so a shut room still reports what's running and what's waiting —
 * see LaneHead.tsx, which owns that whole contract.
 *
 * PAST SESSIONS SIT UNDER THEIR OWN ROOM (her 08-03 ask, corrected: "be able
 * to see past sessions like, within a certain room underneath that room").
 * A room shows what's OPEN in it; the line beneath it is the way back through
 * everything that room has ever held, scoped to that room. It's a door, not a
 * drawer — it goes to /observatory/archive?lane=… where the whole record can
 * be scrolled and searched, because that's a reading surface and this is a
 * standing-and-scanning one. The scoping is the point of putting it here
 * rather than once at the bottom of the page: leaving Coding is a different
 * question from leaving Personal.
 *
 * Terrain is polled ONCE by the page and passed in, not fetched per lane —
 * several lanes must not mean several pollers hitting the same endpoint.
 *
 * SWARMS FOLD. Sessions that have messaged each other form a swarm
 * (swarms.py); in the room the swarm lives in, its members and its helper
 * leave the list and one SwarmCard stands for them. The
 * swarm's own page reuses this same component for its members with
 * `swarmId` set, which shows them as ordinary cards instead of folding them.
 * The room's census still counts swarm members, so a shut room says so when
 * one of them needs her. Swarms come from one shared poll (swarmApi.useSwarms)
 * however many rooms are showing.
 *
 * THE ROOM FROM ABOVE. A room with a room helper (room_helper.py) opens with
 * a RoomMap: every swarm as one stack (its summary,
 * its circle, its members' question cards, a little card per member), the
 * sessions working alone in rows beneath. There the swarms live in the map
 * only: no SwarmCard in the list, so a swarm isn't shown twice. The room
 * helper's own session folds into that map instead of standing in the list.
 *
 * CLOSED SWARMS HIDE. A swarm with fewer than two sessions still at work is
 * closed (swarms.is_closed); it stays off the room unless the "show closed
 * swarms" switch on the room map is on.
 *
 * WAITING, THEN RUNNING, THEN DONE. Every card in a room, session or swarm,
 * stands in one order: the ones waiting on her (orange first, then the ones
 * she's opened, each longest-waiting first), then the ones running now, then
 * the done and handed-on ones with the most recently finished last.
 * roomOrder.ts owns the rule; the swarm's own page gets it through this same
 * component.
 *
 * DONE FOLDS AWAY. The done sessions still counting down to close don't stand
 * among the live cards: they sit in a small Done drawer at the foot of the
 * room (DoneDrawer.tsx), shut by default, with "Done · 3" and any unread
 * closing reports on its line. A done session still asking stays out in the
 * room (roomOrder.foldsIntoDone). The Keeper's slot and a bare card never fold.
 *
 * NOTEBOOKS STAND AT THE TOP OF PERSONAL. Each notebook (her notes kept word
 * for word, docs/notebooks.md) gets a card above the Personal room's sessions
 * (notebooks/NotebookCard.tsx). Not a session: it never closes, idles or folds.
 */

export function SessionLane({
  laneKey,
  heading,
  blurb,
  keeper = false,
  bare = false,
  sessions,
  terrain,
  opened,
  emptyNote,
  onOpen,
  onNew,
  onSetRead,
  onRename,
  onChanged,
  onClose,
  swarmId,
  roster,
  helperInBand = false,
}: {
  /** Which room this is — the key its open/shut state is remembered under, so
   * collapsing Coding doesn't also collapse Personal. */
  laneKey: string;
  heading: string;
  /** The Keeper's slot: one pinned session standing above the rooms, with no
   * title line and no collapse. Her 08-03 ask — the door to her day shouldn't
   * be something she can shut by accident, or something she has to remember
   * which room she filed it in. */
  keeper?: boolean;
  /** Just the cards: no title line, no blurb, never shut, and no folding into
   * swarm cards. For a page that embeds one session's card inside its own
   * section (the Worktrees page's agent detail) — the host already says what
   * it is, and folding would swap the one card for "Nothing here yet". */
  bare?: boolean;
  /** One line under the heading saying what this room IS — the lanes differ in
   * whether they stop and ask, which is invisible unless it's written down. */
  blurb: string;
  /** Every session assigned to this lane, already sorted by the page. */
  sessions: SessionMeta[];
  terrain: TerrainData | undefined;
  /** convId -> last-opened ISO stamp, for the unread accent. */
  opened: Record<string, string>;
  /** What to say when the lane is empty because a colour filter is ON, rather
   * than because there's nothing here. "Tap + to start one" would be a lie in
   * that case — she'd make a session to fill a room that isn't actually empty. */
  emptyNote?: string;
  onOpen: (convId: string) => void;
  /** Start a session in THIS room — the '+' on the title line. Omitted for the
   * Keeper, which has no title line to put it on. */
  onNew?: () => void;
  /** Flip a card's read flag by hand (the dot button on the card). */
  onSetRead?: (convId: string, read: boolean) => void;
  onRename: (session: SessionMeta) => void;
  onChanged?: () => void;
  onClose: (convId: string) => void;
  /** Set on a swarm's own page: this lane IS the swarm, so its members show
   * as ordinary cards rather than folding into a swarm card. */
  swarmId?: number;
  /** Every session the page knows, to read swarm members' colours from —
   * members can live in other rooms. Defaults to this room's own sessions. */
  roster?: SessionMeta[];
  /** The page shows the room helper in the band at its top, so the room map
   * leaves it out (RoomHelperBand.tsx). */
  helperInBand?: boolean;
}) {
  const navigate = useNavigate();
  // The Keeper's slot is never shut — it has no chevron to shut it with. The
  // hook still runs (hooks can't be conditional) and its answer is simply
  // overruled, so a stale stored '0' can't hide the one card that must not
  // hide.
  const [laneOpen, toggleOpen] = useLaneOpen(laneKey);
  const open = keeper || bare || laneOpen;
  // Swarms sit in this room as one card each, and their members (and their
  // helper) leave the room's own list — they're shown inside the swarm. One
  // shared poll for every room (swarmApi.useSwarms). The Keeper's slot never
  // folds: it's the one card that must not hide.
  const { data: allSwarms } = useSwarms();
  const folding = !keeper && !bare && swarmId === undefined;
  // Each swarm read through the roster, so its colour follows the same rule as
  // the session cards and its retired members drop out (roomOrder.swarmView).
  const rosterById = new Map((roster ?? sessions).map((s) => [s.id, s]));
  // Closed swarms (fewer than two sessions still at work) are hidden unless the shared
  // switch shows them (swarmApi.shownSwarms).
  const showClosed = useClosedSwarmsShown();
  const shown = shownSwarms(allSwarms ?? [], showClosed);
  const roomSwarms = shown.filter((s) => s.lane === laneKey);
  const closedHere = (allSwarms ?? []).filter((s) => s.lane === laneKey && s.closed).length;
  const swarmsHere: SwarmView[] = folding ? roomSwarms.map((s) => swarmView(s, rosterById, opened)) : [];
  // The room from above, when this room has a room helper (RoomMap.tsx).
  const { data: roomView } = useRoomView(laneKey, folding);
  const hasRoomMap = folding && !!roomView?.helper_conv;
  // Who leaves the room's own list: the members of every swarm drawn, and
  // every swarm's helper. A hidden closed swarm's members stand in the room
  // again as ordinary cards (the one still at work, if any, working alone);
  // its helper stays out.
  const inASwarm = new Set(
    !folding
      ? []
      : [
          ...shown.flatMap((s) => s.members.map((m) => m.conv)),
          ...(allSwarms ?? []).flatMap((s) => (s.helper_conv ? [s.helper_conv] : [])),
          ...(hasRoomMap ? [roomView!.helper_conv!] : []),
          // Each project room's helper stands in its box on the map.
          ...(hasRoomMap
            ? (roomView!.projects ?? []).flatMap((p) => (p.helper_conv ? [p.helper_conv] : []))
            : []),
        ],
  );
  const rows = orchestraRows(
    sessions.filter((s) => !inASwarm.has(s.id)),
    terrain,
  );
  const byId = new Map(sessions.map((s) => [s.id, s]));

  // Place every card in the room's one order (roomOrder.ts): sessions by their
  // band, swarms by theirs, each ordered inside its band by its own time. With
  // a room map the swarms stand in the map instead (RoomMap.tsx), not here.
  type Placed = { kind: 'row'; row: OrchestraRow } | { kind: 'swarm'; view: SwarmView };
  const places: RoomPlace<Placed>[] = [
    ...(hasRoomMap ? [] : swarmsHere).map((view) => ({
      item: { kind: 'swarm' as const, view },
      ...swarmPlace(view),
    })),
    ...rows.flatMap((row) => {
      const meta = byId.get(row.id);
      if (!meta) return [];
      return [{
        item: { kind: 'row' as const, row },
        ...sessionPlace(meta, opened[row.id]),
      }];
    }),
  ];
  const ordered = orderRoom(places);

  // Lift the done sessions into the Done drawer at the foot of the room
  // (DoneDrawer.tsx). They keep the done band's order in there, most recently
  // finished last. Not in the Keeper's slot or a bare card: those are one card
  // each, and folding it would hide the only thing on show.
  const drawerMeta = (placed: Placed) =>
    placed.kind === 'row' ? byId.get(placed.row.id) : undefined;
  const drawing = !keeper && !bare;
  const folds = (placed: Placed) => {
    const meta = drawerMeta(placed);
    return drawing && !!meta && foldsIntoDone(meta);
  };
  const standing = ordered.filter((placed) => !folds(placed));
  const tucked = ordered.filter(folds);
  const tuckedUnread = unreadDone(
    tucked.flatMap((placed) => drawerMeta(placed) ?? []),
    opened,
  );

  // The census counts swarm members too, so a shut room still says a swarm
  // member needs her.
  const asking = rows.filter((r) => r.pendingApproval || r.awaiting);
  const needing = asking.length + swarmsHere.reduce((n, s) => n + s.counts.needs_input, 0);
  const running =
    rows.filter((r) => r.running && !r.pendingApproval && !r.awaiting).length +
    swarmsHere.reduce((n, s) => n + s.counts.working, 0);
  // Drives the memory poll's cadence: quick while a turn is moving so a start
  // is caught in a couple of seconds, slow when the room is at rest.
  const anyRunning = rows.some((r) => r.running);

  // The title line, built once because BOTH the open and the shut room render
  // it — shut, it's the entire section. One number in the heading and it's the
  // one that asks something of her, which is why the plain size only appears
  // once the room is closed: open, the cards say how many there are just by
  // being there; closed, the size is the only thing left to say.
  // The Keeper has no title line at all: it isn't a room, it's one card, and a
  // heading over a single card is a label telling her what she's already
  // looking at. The teal ring and the 🌙 badge on the card do that work.
  // A bare lane has none either — its host page is the heading.
  const head = keeper || bare ? null : (
    <LaneHead
      heading={heading}
      open={open}
      onToggle={toggleOpen}
      wanting={needing > 0}
      onNew={onNew}
    >
      {needing > 0 ? (
        <span className={styles.waitCount}>
          {needing} need{needing === 1 ? 's' : ''} you
        </span>
      ) : running > 0 ? (
        <span className={styles.count}>{running} running</span>
      ) : !open && rows.length > 0 ? (
        <span className={styles.restCount}>
          {rows.length} {rows.length === 1 ? 'session' : 'sessions'}
        </span>
      ) : null}
    </LaneHead>
  );

  // Shut: the header IS the room. Everything the census promised is already on
  // that line, so nothing that wants her can hide behind the collapse.
  if (!open) {
    return (
      <section className={styles.orchestra} aria-label={heading}>
        {head}
      </section>
    );
  }

  const sectionClass = [styles.orchestra, keeper ? styles.keeperRoom : '']
    .filter(Boolean)
    .join(' ');

  // Draw one card per place, by what it is: a swarm, a gated command, a
  // question, or an ordinary session. Shared by the room's list and its Done
  // drawer, so a done card looks the same in either.
  const card = (placed: Placed) => {
    if (placed.kind === 'swarm') {
      return <SwarmCard key={`swarm-${placed.view.swarm.id}`} view={placed.view} onOpen={onOpen} />;
    }
    const { row } = placed;
    if (row.pendingApproval) {
      return <ApprovalCard key={row.id} row={row} onOpen={onOpen} onChanged={onChanged} />;
    }
    if (row.awaiting) {
      return (
        <AwaitingCard
          key={row.id}
          row={row}
          planLine={planSummary(byId.get(row.id))}
          onOpen={onOpen}
          onChanged={onChanged}
        />
      );
    }
    const meta = byId.get(row.id);
    if (!meta) return null;
    return (
      <SessionCard
        key={row.id}
        row={row}
        meta={meta}
        openedAt={opened[row.id]}
        live={anyRunning}
        onOpen={onOpen}
        onSetRead={onSetRead}
        onRename={onRename}
        onClose={onClose}
        onChanged={onChanged}
      />
    );
  };

  return (
    <section className={sectionClass} aria-label={heading}>
      {head}
      {keeper || bare ? null : <p className={styles.blurb}>{blurb}</p>}

      {/* The notebooks, above everything else in Personal (NotebookCard.tsx). */}
      {laneKey === 'personal' && folding ? <NotebookCards /> : null}

      {hasRoomMap ? (
        <RoomMap
          room={laneKey}
          view={roomView!}
          swarms={swarmsHere}
          closedCount={closedHere}
          rosterById={rosterById}
          onOpen={onOpen}
          onChanged={onChanged}
          helperInBand={helperInBand}
        />
      ) : null}

      {ordered.length === 0 ? (
        <div className={styles.idle}>
          <span className={styles.idleDot} aria-hidden="true" />
          {emptyNote ?? 'Nothing here yet — tap + beside the heading to start one.'}
        </div>
      ) : standing.length > 0 ? (
        <div className={styles.rows}>{standing.map(card)}</div>
      ) : null}

      {/* The done ones, folded at the foot of the room (DoneDrawer.tsx). */}
      {tucked.length > 0 ? (
        <DoneDrawer laneKey={laneKey} count={tucked.length} unread={tuckedUnread}>
          {tucked.map(card)}
        </DoneDrawer>
      ) : null}

      {/* The way back through this room. Under the cards, inside the collapse —
          it belongs to the room, so it goes when the room shuts.
          Not offered in the Keeper slot: that's one standing session, and
          "past Keepers" are rolled-over days that live in Personal's record.
          Nor on a swarm's page: a swarm isn't a room with an archive.
          [prompt: "be able to see past sessions like, within a certain room
          underneath that room ... not within each chat session"] */}
      {keeper || swarmId !== undefined ? null : (
        <button
          type="button"
          className={styles.pastLink}
          onClick={() =>
            void navigate({ to: '/observatory/archive', search: { lane: laneKey } })
          }
        >
          Past sessions in {heading} →
        </button>
      )}
    </section>
  );
}
