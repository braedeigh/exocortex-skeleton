import { useState } from 'react';
import { createPortal } from 'react-dom';
import { createRootRoute, Outlet, redirect, useRouterState } from '@tanstack/react-router';
import { SudoHost } from '../features/sudo/SudoHost';
import { FileRequestHost } from '../features/fileedit/FileRequestHost';
import { PrivateViewHost } from '../features/privateview/PrivateViewHost';
import { ApprovalsHost } from '../features/approvals';
import { TopTabs } from '../shell/TopTabs';
import { SplitLayout } from '../shell/SplitLayout';
import { SessionsProvider } from '../shell/SessionsContext';
import { ScrollTopStrip } from '../shell/ScrollTopStrip';
import { NewBuildBar } from '../shell/NewBuildBar';
import { useFrameBridge } from '../shell/frameBridge';
import { useDocScrollLock } from '../shell/useDocScrollLock';
import { useKeyboardFit } from '../shell/useKeyboardFit';
import { useMediaQuery, DESKTOP_QUERY } from '../shell/useMediaQuery';
import { useInPanel } from '../shell/panels/panelContext';
import { SETUP_PATH, isStandalone, standaloneRedirect } from '../shell/standalone';
import { FirstRunPage } from '../features/setup/FirstRunPage';
import { setupFinishedBefore, useStandaloneStatus } from '../features/setup/setupApi';
import { setupGate } from '../features/setup/setupCheck';

export const Route = createRootRoute({
  // Keep the desktop app inside the pages it holds. This runs before every
  // navigation, in the window and in each workspace tile, so one check covers
  // every link, bookmark and redirect in the app: anything outside the
  // Observatory and Terrain is sent to the app's own front page instead. On
  // the normal site it does nothing. The list lives in shell/standalone.ts.
  beforeLoad: ({ location }) => {
    if (!isStandalone()) return;
    const home = standaloneRedirect(location.pathname, window.matchMedia(DESKTOP_QUERY).matches);
    if (home) throw redirect({ to: home });
  },
  component: RootLayout,
});

/**
 * The router root, which now has to answer a question it never used to: am I
 * the window, or am I a tile inside one?
 *
 * Workspace tiles show a page by running a second router over this same route
 * tree (shell/panels/RoutePanel.tsx). Without the check below, a tile would
 * draw the whole app inside itself — tab strip, workspace, and all — and then
 * do it again inside that. So a tile gets PanelRoot: the page, nothing else.
 *
 * The two are separate components rather than one with an `if`, because each
 * runs its own hooks and only the window's should run once per window. Mounting
 * the approvals queue, the frame bridge, the scroll lock or the keyboard fit once per tile would
 * poll several times over and pop one approval sheet per tile.
 */
function RootLayout() {
  // A shared recipe (/share/...) is someone else's page: no tabs, no shell.
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const inPanel = useInPanel();
  return inPanel || pathname.startsWith('/share/') ? <PanelRoot /> : <WindowRoot />;
}

/** A tile: just the page, filling the tile's body. data-route-host marks it as
 * the box the page lives in, which the composer measures its room from
 * (ui/ComposerGrip.tsx), the way the window's own pages use #content-host. */
function PanelRoot() {
  return (
    <div data-route-host style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex', flexDirection: 'column' }}>
      <Outlet />
    </div>
  );
}

/**
 * The window itself: the shell as it has always been. On authed desktop
 * SplitLayout hands this content to the workspace as its primary tile — the
 * one the browser URL and the tab strip drive — so everything below is
 * unchanged by panels existing.
 *
 * No bottom bar — body{overflow:hidden} (index.css) plus this flex chain
 * (#root -> main -> SplitLayout -> content host, all flex:1/min-height:0)
 * keeps only the content host scrollable, so native routes scroll inside
 * themselves instead of the whole page scrolling.
 *
 * SessionsProvider wraps TopTabs + Outlet (not just the /chat route) so the
 * mobile Chat tab's label and the /chat route's session switcher share one
 * live useSessions() instance — see SessionsContext.tsx. Only enabled on
 * mobile+authed: desktop has no terminal to list, and public
 * visitors get neither.
 */
function WindowRoot() {
  useFrameBridge();
  // The document must never stay scrolled (body{overflow:hidden}, panes
  // scroll internally) — enforce it (see useDocScrollLock).
  useDocScrollLock();
  // With the phone keyboard open, the app shrinks to the space above it so
  // the page holds still instead of sliding under the status bar.
  useKeyboardFit();
  const isDesktop = useMediaQuery(DESKTOP_QUERY);
  const isPublic = typeof window !== 'undefined' && window.VIEW_MODE === 'public';

  // Stand the first-run screen in front of the desktop app until it's set up.
  // Only the desktop app asks; the normal site never makes this request.
  // `finishedNow` is this window's own "Open the app" press, so the screen
  // goes the moment the button is pressed. What decides: setupCheck.ts.
  const standalone = isStandalone();
  const setupStatus = useStandaloneStatus(standalone);
  const [finishedNow, setFinishedNow] = useState(false);
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const gate = !standalone
    ? 'app'
    : setupGate({
        status: setupStatus.data ?? null,
        unreachable: setupStatus.isError && !setupStatus.data,
        finishedBefore: finishedNow || setupFinishedBefore(),
      });
  if (gate !== 'app' && pathname !== SETUP_PATH) {
    return (
      <main style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex', flexDirection: 'column' }}>
        {gate === 'setup' ? (
          <FirstRunPage appName={window.APP_META?.name} onOpen={() => setFinishedNow(true)} />
        ) : null}
      </main>
    );
  }

  return (
    <main style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex', flexDirection: 'column' }}>
      <ScrollTopStrip />
      {/* Says when the server has a newer build than this open page, with a
          Reload button. Not in the desktop app, whose page and server ship
          together, and not for public visitors. */}
      <NewBuildBar enabled={!standalone && !isPublic} />
      {/* The tab strip is handed over SEPARATELY from the content because on
          authed desktop the workspace puts it INSIDE the primary tile's header
          row rather than above it. Stacking a tile header on top of the tab
          strip meant three rows of chrome saying overlapping things; this way
          the tile's name and its split controls share the row the tabs were
          already using. Mobile and public visitors just get it back on top,
          which is where it always was. */}
      {/* The desktop app has no terminal sessions to list, so the provider
          stays off there too. */}
      <SessionsProvider enabled={!isDesktop && !isPublic && !standalone}>
        <SplitLayout chrome={<TopTabs />}>
          <div
            id="content-host"
            style={{ flex: 1, minHeight: 0, position: 'relative', display: 'flex', flexDirection: 'column' }}
          >
            <Outlet />
          </div>
        </SplitLayout>
        {/* The popups stand at window level, outside every panel. A panel is its
            own measuring box for anything fixed inside it, and automatic full
            screen can hide any panel, so inside one they'd sit in the wrong
            place or not show at all. A portal keeps them in this React tree
            (providers, router) while they sit on <body>. */}
        {createPortal(
          <>
              {/* Keeper-staged change queue — polls /api/pending, renders nothing
                  when empty. Mounted at the root so approvals surface on every
                  page (the legacy dashboard polled this globally too). */}
              {/* Not in the desktop app: its server has no pending queue. */}
              {!isPublic && !standalone ? <ApprovalsHost /> : null}
              {/* Agents' sudo requests — the bottom popup with a password box.
                  Polls /api/sudo/requests, renders nothing when none are open. */}
              {!isPublic ? <SudoHost /> : null}
              {/* Sessions asking her to open a file and edit it — the same bottom
                  popup, taking turns with sudo. Polls /api/file-edit/requests.
                  Not in the desktop app: its server has no such door. */}
              {!isPublic && !standalone ? <FileRequestHost /> : null}
              {/* Files an agent put on her screen for a few minutes (the
                  driver's license she asked for) — the same popup, after sudo
                  and before file requests. Polls /api/private-view. */}
              {!isPublic && !standalone ? <PrivateViewHost /> : null}
          </>,
          document.body,
        )}
      </SessionsProvider>
    </main>
  );
}
