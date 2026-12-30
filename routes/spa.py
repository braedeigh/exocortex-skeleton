"""The React SPA shell — serves `frontend/dist/` and replaces split.html as the
front door ("/") of the site. See `routes/shell.py` for the old shell, kept
reachable at "/classic" as a rollback path, and the design doc this implements
(`react-shell-design.md`).

URL scheme:
  - "/" and every SPA route ("/todos", "/legacy/<tab>", "/journal", "/research",
    "/settings", "/files", "/chat") → `frontend/dist/index.html`, with `window.THEME_OVERRIDES`,
    `window.VIEW_MODE`, `window.PUBLIC_ONLY`, `window.STANDALONE`, `window.BASED_FOODS_URL` and `window.PUBLIC_INTRO_HTML` injected before `</head>`.
    Client-side routing (TanStack Router) takes it from there. Cache-Control:
    no-store — this HTML is the one thing here that's never safe to cache (the
    injected values are per-request).
  - "/apps/<id>.webmanifest" and "/apps/<id>-<size>.png" → one app's own
    manifest and Home Screen icons (appmap.py, apps.json). A page asked for
    with `?app=<id>` links that manifest and wears that app's name and icon;
    without one it links no manifest. See docs/apps.md.
  - "/api/build" → the name of the build in `dist/` right now, so an open
    page can tell it has fallen behind.
  - "/assets/<path>" → the hashed, content-addressed build output — safe to
    cache forever.
  - "/geo/<file>" → the US county/state boundary GeoJSON the Ecosystem map
    draws its outlines from (`frontend/public/geo/`, copied into `dist/geo/`
    by the build). Cached for a day: the counties file is ~3MB and never
    changes between builds. Without this route every county/state source on
    the map silently fell back to a dot — the fetch got a 404 page, not JSON.
  - single-segment root files vite-plugin-pwa writes into `dist/` (manifest,
    the SW registration shim, the service worker itself, its workbox runtime
    chunk, the PWA icons) → served from `dist/`, revalidated every time except
    the service worker itself, which is no-store (it must never come from a
    stale cache or updates can't reach clients).

Every page is native now (2026-07-09) — the strangler-fig `/tab/<name>`
iframes and the `/classic` rollback shell are gone with the legacy frontend
(archived in the owner's vault at reference/old-frontend/). `/legacy/<tab>`
survives only as a redirect for old bookmarks.
"""
import json
import re
from html import escape
from pathlib import Path

from flask import request, make_response, send_from_directory, abort, jsonify

import appmap
import config
from routes.settings import load_theme
from routes.shell import _load_public_intro_html

DIST_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"

# Tabs with a native SPA route at /<tab> (today lives at /todos).
_NATIVE_TABS = frozenset(
    ("map", "kitchen", "inventory", "money", "car", "meditation", "media",
     "movement", "body", "ideas", "ecosystem", "housing", "people", "travel")
)
ASSETS_DIR = DIST_DIR / "assets"
GEO_DIR = DIST_DIR / "geo"
INDEX_PATH = DIST_DIR / "index.html"

# Extensions vite-plugin-pwa writes as loose files directly under dist/ (as
# opposed to the hashed dist/assets/ bundle). Anything else at a single path
# segment 404s same as before this route existed.
_ROOT_FILE_EXTS = {".js", ".webmanifest", ".png", ".svg", ".ico"}


def build_id():
    """Name the page build now sitting in frontend/dist/.

    The built index.html points at its main script and stylesheet by names
    that carry a hash of their contents ("index-CohfYSG0.js"), so those names
    change exactly when the build does. They are sorted and joined into one
    string. The page reads the same names off its own document
    (frontend/src/shell/newBuild.ts) and compares. Answers "" while a build
    is being written and index.html is briefly missing.
    """
    try:
        html = INDEX_PATH.read_text()
    except OSError:
        return ""
    return "+".join(sorted(set(re.findall(r"/assets/(index-[\w-]+\.(?:js|css))", html))))


def _app_head(html, app_id):
    """Dress the page as one app: its manifest, its icon, its name.

    A phone's "Add to Home Screen" reads the manifest the page links, so the
    link has to name the app being added — /journal?app=journal links the
    Journal's. The apple-touch-icon and the titles are what an iPhone shows
    under the icon. With no app (or an id that isn't one) the page links no
    manifest at all: there is no everything-app to install any more.
    """
    entry = appmap.app(app_id)
    if entry is None or config.standalone():
        return html
    name = escape(entry["name"])
    html = html.replace('href="/icon-192.png"', f'href="{appmap.icon_path(app_id, 192)}"')
    html = re.sub(r"<title>.*?</title>", f"<title>{name}</title>", html, count=1, flags=re.S)
    return html.replace(
        "</head>",
        f'<link rel="manifest" href="/apps/{app_id}.webmanifest">'
        f'<meta name="apple-mobile-web-app-title" content="{name}"></head>',
        1,
    )


def _spa_response():
    """Render frontend/dist/index.html with the shell's boot globals injected.

    Reads the view mode off `request.view_mode` (set by server.py's
    before_request gate in production) via getattr so a bare test app — which
    has no such gate — still renders (defaulting to "authed"), same pattern
    routes/shell.py's _split_response uses. `?app=<id>` dresses the page as
    that app (_app_head).
    """
    view_mode = getattr(request, "view_mode", "authed")
    # "</" escaped so no value can close the injected <script> tag early
    theme_json = json.dumps(load_theme()).replace("</", "<\\/")
    intro_json = (
        json.dumps(_load_public_intro_html()).replace("</", "<\\/")
        if view_mode == "public"
        else "null"
    )
    profile = config.get_profile()
    meta_json = json.dumps(
        {"name": profile["app_name"], "owner": profile["owner_name"], "version": config.APP_VERSION,
         # The owner's main site, on a public mirror: the header's way back.
         "home_site": config.home_site()}
    ).replace("</", "<\\/")
    injected = (
        "<script>"
        f"window.THEME_OVERRIDES = {theme_json};"
        f'window.VIEW_MODE = "{view_mode}";'
        # A public-only mirror has no login page, so the shell hides its
        # Sign-in buttons rather than pointing strangers at a 404.
        f"window.PUBLIC_ONLY = {'true' if config.public_only() else 'false'};"
        # The desktop app (config.standalone): the shell shows only the
        # Observatory and Terrain, and a first-run screen.
        f"window.STANDALONE = {'true' if config.standalone() else 'false'};"
        # Extra pages the desktop app's server also serves, by name: the
        # Journal (standalone_journal.py). Empty on the live site, which
        # serves everything and never reads it.
        f"window.STANDALONE_EXTRAS = {'[\"journal\"]' if config.standalone() else '[]'};"
        f"window.PUBLIC_INTRO_HTML = {intro_json};"
        f"window.APP_META = {meta_json};"
        # Where this install's Based Foods app lives, for the link in each
        # app's tabs (config.based_foods_url); "" draws no link.
        f"window.BASED_FOODS_URL = {json.dumps(config.based_foods_url())};"
        "</script></head>"
    )
    html = _app_head(INDEX_PATH.read_text(), request.args.get("app"))
    html = html.replace("</head>", injected, 1)
    resp = make_response(html)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def register(app):

    @app.route("/")
    @app.route("/todos")
    @app.route("/todos/editor")
    @app.route("/journal")
    @app.route("/research")
    @app.route("/wiki")
    @app.route("/wiki/<slug>")
    @app.route("/threads")
    @app.route("/threads/<slug>")
    @app.route("/transcripts")
    @app.route("/settings")
    @app.route("/files")
    @app.route("/chat")
    @app.route("/notes")
    @app.route("/recordings")
    # The observatory (renamed from "bots" 07-24 — the persona concept
    # keeps the name "bot" everywhere; only this surface's URL changed).
    # /bots/* stays reachable too, for old bookmarks and cached PWA clients.
    @app.route("/observatory")
    @app.route("/observatory/<path:rest>")
    @app.route("/bots")
    @app.route("/bots/<path:rest>")
    # Native dashboard tabs (ported from /tab/<name>):
    @app.route("/map")
    @app.route("/kitchen")
    @app.route("/inventory")
    @app.route("/money")
    @app.route("/car")
    @app.route("/meditation")
    @app.route("/media")
    @app.route("/movement")
    @app.route("/body")
    @app.route("/ideas")
    # The Food area: the map (/food), every food, one food's page and the
    # review list (/food/<rest>). /ecosystem is a client-side redirect to /food.
    @app.route("/ecosystem")
    @app.route("/food")
    @app.route("/food/<path:rest>")
    @app.route("/housing")
    # The home's lights (features/home, routes/home.py).
    @app.route("/home")
    # The ear on her phone (features/ear, routes/ear_phone.py).
    @app.route("/ear")
    @app.route("/people")
    @app.route("/travel")
    # Native standalone pages (ported from their Flask templates):
    @app.route("/person/<slug>")
    @app.route("/personality")
    @app.route("/scratchpad")
    @app.route("/vscode")
    @app.route("/food-map")
    # The frozen swarm, the Observatory's exhibit (routes/swarm_demo.py).
    @app.route("/demo/swarm")
    @app.route("/about")
    # Session-visualization surfaces (born native, no Flask ancestor):
    @app.route("/terrain")
    # The fairy cast, drawn (features/fairies).
    @app.route("/fairies")
    # ...and the pages under it: /terrain/files (the heatmap, where /terrain
    # lands), /terrain/map and every other room — each a full page in the SPA,
    # not a child panel. Without this, a refresh or a pasted link inside any
    # of them 404'd.
    @app.route("/terrain/<path:rest>")
    # The database's own page: the collection map, the read-only console and
    # the sandbox. Also reachable as a room inside /terrain.
    @app.route("/sql")
    # One file, read-only (?repo=&path=) — where the observatory's session
    # cards send a tapped file, so it opens in the split's right pane.
    @app.route("/code")
    @app.route("/atlas")
    @app.route("/sessions")
    @app.route("/automations")
    # The build queue (routes/buildtodo.py serves its data). Listed here for
    # the same reason /terrain/<rest> is: the client-side router handles a tap
    # on the tab, but a refresh, a pasted link, or a PWA cold-start on /build
    # hits Flask first — and the catch-all below only serves loose files out of
    # dist/, so without this line those all 404.
    @app.route("/build")
    # Shared recipes: one by its link, and the list of all shared ones. Open
    # to visitors (public_config.PUBLIC_PATHS); the page draws without the shell.
    @app.route("/share/recipes")
    @app.route("/share/r/<rest>")
    # Ask, the plain claude.ai-style chat (routes/ask.py): a new chat, and one
    # chat by its id.
    @app.route("/ask")
    @app.route("/ask/<rest>")
    def spa_shell(tab=None, slug=None, rest=None):
        return _spa_response()

    @app.route("/legacy/<tab>")
    def spa_legacy_tab(tab):
        # The strangler-fig iframe route is gone — every tab is native now.
        # Keep old /legacy/<tab> bookmarks working.
        from flask import redirect

        target = f"/{tab}" if tab in _NATIVE_TABS else "/todos"
        return redirect(target, code=302)

    @app.route("/index.html")
    def spa_index_file():
        # The service worker precaches "index.html" verbatim (vite-plugin-pwa
        # computes its revision hash from the raw build output), so this must
        # serve the un-injected dist file — and must exist: if it 404s, every
        # SW update fails to install and clients keep their stale service
        # worker (and its cached shell) forever.
        resp = make_response(send_from_directory(DIST_DIR, "index.html"))
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    # Tell an open page which build the server has now, so it can offer a
    # reload when its own is older (frontend/src/shell/NewBuildBar.tsx). Never
    # cached: an old answer here would hide exactly the news it carries.
    # Prompt: "add a small 'A newer version is ready — Reload' bar that
    # appears when the server has a newer build than the page you have open"
    @app.route("/api/build")
    def spa_build():
        resp = jsonify({"build": build_id()})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/assets/<path:filename>")
    def spa_asset(filename):
        resp = make_response(send_from_directory(ASSETS_DIR, filename))
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    # Boundary outlines for the Ecosystem map. Only .geojson, only from
    # dist/geo/ — send_from_directory refuses anything that escapes the dir.
    # Prompt: "i am wanting the county outlines to display rather than dots"
    @app.route("/geo/<path:filename>")
    def spa_geo_file(filename):
        if not filename.endswith(".geojson"):
            abort(404)
        resp = make_response(send_from_directory(GEO_DIR, filename))
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    # One app's web manifest, and its Home Screen icons (appmap.py). Each app
    # gets its own manifest so a phone installs each one as a separate app.
    # Open to visitors (public_config): a phone fetches the manifest without
    # the login cookie.
    # Prompt: "separate PWAs for now."
    @app.route("/apps/<filename>")
    def spa_app_file(filename):
        if filename.endswith(".webmanifest"):
            manifest = appmap.manifest(filename[: -len(".webmanifest")])
            if manifest is None:
                abort(404)
            resp = make_response(json.dumps(manifest, ensure_ascii=False))
            resp.headers["Content-Type"] = "application/manifest+json"
            resp.headers["Cache-Control"] = "no-cache"
            return resp
        if not filename.endswith(".png"):
            abort(404)
        resp = make_response(send_from_directory(DIST_DIR / "apps", filename))
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/<filename>")
    def spa_root_file(filename):
        path = DIST_DIR / filename
        if not path.is_file() or path.suffix not in _ROOT_FILE_EXTS:
            abort(404)
        # No service worker in the desktop app: a cached shell on localhost
        # only ever shows a stale page after an update.
        if config.standalone() and filename in ("sw.js", "registerSW.js"):
            abort(404)
        resp = make_response(send_from_directory(DIST_DIR, filename))
        resp.headers["Cache-Control"] = "no-store" if filename == "sw.js" else "no-cache"
        return resp
