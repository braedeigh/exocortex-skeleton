import { TAB_ROUTES, VALID_TABS } from '../tabs';
import { SETUP_PATH, isStandalone, standaloneSectionIds } from '../standalone';

/**
 * sections.ts — what a tab stands for.
 *
 * A tab isn't a page, it's a SECTION: a family of pages with one front page
 * you can always get back to. The Observatory tab covers the roster and every
 * conversation under it; its front page is the roster. That's what makes the
 * rule work — a tab names its section, except the one you're currently inside,
 * which names what you're actually looking at, and clicking that one takes you
 * back up to the front page.
 *
 * WHICH SECTION A PAGE BELONGS TO is decided by longest match, not first
 * match. /terrain/pond has to land on Pond even though Terrain also claims
 * /terrain — and it does, because Pond's claim is longer. Getting this
 * backwards would make the Pond tab impossible to ever show as active.
 *
 * WHEN TWO CLAIMS ARE THE SAME LENGTH, the one listed first wins. That's why
 * Ecosystem, Kitchen and Money sit ABOVE Dashboard below: each shares an exact
 * claim with Dashboard, and if Dashboard came first their tabs could never light up. Move it and
 * sections.test.ts will say so.
 *
 * A section with NO claims is a pure shortcut: it can be pinned and clicked,
 * but it never lights up. The Keeper is one — it's a particular conversation
 * inside the Observatory rather than a place of its own, so while you're
 * reading it the tab that's active is Observatory, wearing that conversation's
 * name.
 *
 * THE APPS ARE MADE OF SECTIONS. Each app's tabs (apps.json) name section
 * ids, so the phone strip and a desktop pane wearing that app draw the same
 * tabs from this one list. See appTabs.ts.
 *
 * THE DESKTOP APP HOLDS FEWER. There, only the Observatory and Terrain exist
 * (shell/standalone.ts), so SECTIONS is cut down to the ids that file names,
 * plus Setup, which exists nowhere else. See sectionsFor below.
 *
 * Touches: tabSets.ts (which sections a bar holds), TabBar.tsx (draws them),
 * routes/tabsets.py (stores the ids, and never interprets them — adding a
 * section is a change to this file alone), standalone.ts (the desktop app's
 * list).
 */

export interface Section {
  id: string;
  label: string;
  icon: string;
  /** Where the tab goes: the section's front page. */
  home: string;
  /** Path prefixes this section owns. Empty = a shortcut that never lights up. */
  claims: string[];
}

/** Every section there is, on either kind of install. */
export const ALL_SECTIONS: Section[] = [
  { id: 'observatory', label: 'Observatory', icon: '🔭', home: '/observatory', claims: ['/observatory'] },
  // A conversation, not a place — see the header note on shortcuts.
  // `?conv=latest` resolves to the pinned Keeper session server-side.
  { id: 'keeper', label: 'Keeper', icon: '🕯', home: '/observatory/session?conv=latest', claims: [] },
  { id: 'research', label: 'Research', icon: '🔎', home: '/research/claims', claims: ['/research'] },
  { id: 'terrain', label: 'Terrain', icon: '🗺', home: '/terrain/files', claims: ['/terrain'] },
  { id: 'pond', label: 'Pond', icon: '🐟', home: '/terrain/pond', claims: ['/terrain/pond'] },
  // The fairy cast, drawn (features/fairies). The page's own heading comes
  // from the owner's fairy_cast.json; the tab keeps the generic word.
  { id: 'fairies', label: 'Fairies', icon: '🧚', home: '/fairies', claims: ['/fairies'] },
  // The journal's index: every thread and person, threads grouped by front
  // (features/wiki).
  { id: 'wiki', label: 'Wiki', icon: '📖', home: '/wiki', claims: ['/wiki'] },
  { id: 'flow', label: 'Flow', icon: '🫧', home: '/terrain/flow', claims: ['/terrain/flow'] },
  { id: 'workshop', label: 'Workshop', icon: '🛠', home: '/terrain/workshop', claims: ['/terrain/workshop'] },
  { id: 'activity', label: 'Activity', icon: '🧾', home: '/terrain/activity', claims: ['/terrain/activity'] },
  { id: 'journal', label: 'Journal', icon: '📓', home: '/journal', claims: ['/journal'] },
  // The Food area — the map, every food, one food's page, the review list —
  // as one tab. Its id stays 'ecosystem' because saved tab sets store it.
  // Has to stay ahead of Dashboard, which claims /food too (see the header);
  // /ecosystem is still claimed because it redirects here.
  // Prompts: "i want to be able to access my ecosystem map on my tabs on the
  // right side of the split screen"; then "remaking the frontend to be in one
  // place" — the map, food profiles and research as one Food area.
  { id: 'ecosystem', label: 'Food', icon: '🌱', home: '/food', claims: ['/food', '/ecosystem'] },
  // Kitchen, promoted the same way and for the same reason — it has to stay
  // ahead of Dashboard too. Prompt: "currently can't see my kitchen view from
  // the desktop. add a tab to the desktop please such that i can click into it
  // from there"
  { id: 'kitchen', label: 'Kitchen', icon: '🍳', home: '/kitchen', claims: ['/kitchen'] },
  // Money, promoted the same way — ahead of Dashboard for the same reason.
  // Prompt: "add my money tab to my dropdown menu on desktop"
  { id: 'money', label: 'Money', icon: '💰', home: '/money', claims: ['/money'] },
  // The dashboard is fifteen routes wearing one name (tabs.ts), and its own
  // sub-tab row is how you move between them. Ecosystem, Kitchen and Money are
  // claimed above too; they stay in this list so the Dashboard's sub-tab row still works there.
  {
    id: 'dashboard',
    label: 'Dashboard',
    icon: '☀',
    home: '/todos',
    claims: VALID_TABS.map((t) => TAB_ROUTES[t]),
  },
  // The apps' own tabs (apps.json, shell/apps.ts): each app's strip is made
  // of sections, so the pages it holds that had no section get one here.
  // Listed AFTER Dashboard on purpose: four of them share a claim with it,
  // and on her own tab sets the Dashboard keeps those pages as it always
  // has. Where an app's set is pinned, its own section wins — the anchors are
  // passed to sectionForUrl as `prefer` (TabBar.tsx, Workspace.tsx).
  { id: 'todos', label: 'To Do', icon: '☑️', home: '/todos', claims: ['/todos'] },
  { id: 'map', label: 'Life Map', icon: '🗺', home: '/map', claims: ['/map'] },
  { id: 'fronts', label: 'Fronts', icon: '🧭', home: '/fronts', claims: ['/fronts'] },
  { id: 'people', label: 'People', icon: '👥', home: '/people', claims: ['/people', '/person'] },
  { id: 'body', label: 'Body', icon: '🩺', home: '/body', claims: ['/body'] },
  { id: 'ideas', label: 'Ideas', icon: '💡', home: '/ideas', claims: ['/ideas'] },
  { id: 'media', label: 'Media', icon: '🎬', home: '/media', claims: ['/media'] },
  { id: 'inventory', label: 'Inventory', icon: '📦', home: '/inventory', claims: ['/inventory'] },
  // The home's lights (features/home): one card per bulb, plus Both.
  { id: 'home', label: 'Lights', icon: '🏠', home: '/home', claims: ['/home'] },
  // The ear on her phone (features/ear).
  { id: 'ear', label: 'Ear', icon: '👂', home: '/ear', claims: ['/ear'] },
  { id: 'automations', label: 'Automations', icon: '⏰', home: '/automations', claims: ['/automations'] },
  // Ask, the plain claude.ai-style chat (features/ask) — its own app too.
  { id: 'ask', label: 'Ask', icon: '💬', home: '/ask', claims: ['/ask'] },
  // The Observatory's session list under the name the Journal app gives it.
  // A shortcut (no claims): reading a session, Observatory is the section.
  { id: 'sessions', label: 'Sessions', icon: '💬', home: '/observatory', claims: [] },
  { id: 'code', label: 'Code', icon: '📄', home: '/code', claims: ['/code'] },
  { id: 'threads', label: 'Threads', icon: '🧵', home: '/threads', claims: ['/threads'] },
  { id: 'files', label: 'Files', icon: '🗂️', home: '/files', claims: ['/files'] },
  { id: 'sql', label: 'SQL lab', icon: '🗃', home: '/sql', claims: ['/sql'] },
  // Transcripts, Notes, Scratchpad, Recordings and Build are set down in shed/unvisited-2026-10-10.
  { id: 'settings', label: 'Settings', icon: '⚙️', home: '/settings', claims: ['/settings'] },
  // The desktop app's first-run screen, opened again. Desktop app only.
  { id: 'setup', label: 'Setup', icon: '🧰', home: SETUP_PATH, claims: [SETUP_PATH] },
];

/**
 * The sections one kind of install offers.
 *
 * The normal site gets everything except Setup. The desktop app gets only
 * the ids standalone.ts lists (`sectionIds`, passed in by tests), in that
 * file's order. Everything else in this
 * file reads SECTIONS, so a section that isn't offered can't be pinned, can't
 * light up, and is skipped if a saved tab set still names it.
 */
export function sectionsFor(standalone: boolean, sectionIds: readonly string[] = standaloneSectionIds()): Section[] {
  if (!standalone) return ALL_SECTIONS.filter((section) => section.id !== 'setup');
  return sectionIds
    .map((id) => ALL_SECTIONS.find((section) => section.id === id))
    .filter((section): section is Section => Boolean(section));
}

/** The sections THIS install offers. Decided once, when the page loads: the
 * server's flag is already in the page by then and never changes. */
export const SECTIONS: Section[] = sectionsFor(isStandalone());

export function sectionById(id: string): Section | undefined {
  return SECTIONS.find((s) => s.id === id);
}

/** Strip the query and any trailing slash — everything here matches on path. */
export function pathOf(url: string): string {
  return url.split('?')[0].replace(/\/$/, '') || '/';
}

/** True when `path` is inside `claim` — the claim itself, or a page under it.
 *  The boundary check is what stops /codex being counted as part of /code. */
function owns(claim: string, path: string): boolean {
  return path === claim || path.startsWith(claim + '/');
}

/** Which section this page belongs to. Longest claim wins (see the header).
 *
 * `prefer` names sections that win over any others that claim the page — the
 * ones pinned on the bar asking. An app's own set holds To Do, while the
 * Dashboard (listed first) claims /todos too; on that app's bar the page is
 * To Do, on her own sets it stays the Dashboard's. */
export function sectionForUrl(url: string, prefer: readonly string[] = []): Section | null {
  const path = pathOf(url);
  let best: Section | null = null;
  let bestRank = -1;
  for (const s of SECTIONS) {
    const bonus = prefer.includes(s.id) ? 100_000 : 0;
    for (const claim of s.claims) {
      if (owns(claim, path) && claim.length + bonus > bestRank) {
        best = s;
        bestRank = claim.length + bonus;
      }
    }
  }
  return best;
}

/**
 * The best name for the page itself, without asking the server anything.
 *
 * Used for the active tab, which wears where you actually are rather than the
 * section's name. A file gets its filename; anything the URL can't describe
 * falls back to the section. A conversation is the case the URL genuinely
 * can't answer — TabBar fills that one in from the roster it already has
 * loaded, and until then this is what shows.
 */
export function pageLabel(url: string): string {
  const path = pathOf(url);
  const section = sectionForUrl(url);

  if (path === '/code') {
    const file = new URLSearchParams(url.split('?')[1] ?? '').get('path');
    if (file) return file.split('/').filter(Boolean).pop() ?? file;
  }
  if (section) {
    // Sitting on the front page — the section's own name is the right answer.
    if (pathOf(section.home) === path) return section.label;
    // A named room under a section (/terrain/usage, /observatory/archive).
    const tail = path.slice(pathOf(section.claims[0] ?? '').length).replace(/^\//, '');
    const first = tail.split('/')[0];
    if (first && !first.startsWith('$')) {
      return first.charAt(0).toUpperCase() + first.slice(1);
    }
    return section.label;
  }
  const last = path.split('/').filter(Boolean).pop();
  return last ? last.charAt(0).toUpperCase() + last.slice(1) : 'Page';
}

/** The conversation this url is showing, if it is showing one. TabBar swaps
 *  the roster's title in for it. */
export function convIdOf(url: string): string | null {
  if (!pathOf(url).startsWith('/observatory/')) return null;
  const conv = new URLSearchParams(url.split('?')[1] ?? '').get('conv');
  return conv && conv !== 'latest' ? conv : null;
}
