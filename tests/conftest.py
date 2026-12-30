"""Shared pytest fixtures.

The whole app reads and writes JSON through ``store`` (see store.py). Every test
gets its own throwaway data directory by monkeypatching ``store.DATA_DIR`` to a
pytest ``tmp_path`` — so tests never touch real data and never collide with each
other. Route tests build a *minimal* Flask app that registers only the blueprint
under test, which keeps them fast and free of server.py's startup/auth machinery.
"""
import os
import pathlib
import tempfile

import pytest

# QUARANTINE THE WHOLE PROCESS BEFORE store IS IMPORTED.
#
# store.py resolves every root from an env var AT IMPORT TIME, and the
# `data_dir` fixture only monkeypatches store.DATA_DIR for the duration of a
# test. Anything that writes OUTSIDE that window — a detached worker thread
# outliving its test, an atexit hook, a subprocess — uses the import-time value.
# So the import-time value has to already be a throwaway, or those writes land
# wherever the environment happens to point.
#
# This used to be `setdefault`, which is a no-op when the var is ALREADY SET —
# and it is set for any session the app itself spawns (gunicorn's environment is
# inherited straight through, EXOCORTEX_DATA_DIR = the live vault). Running the
# suite from inside one of those sessions pointed the store at real data, and a
# leaked worker thread wrote a test's empty index over the owner's session
# roster. Overriding — never defaulting — is what makes the suite safe to run
# from anywhere, including from inside the running app.
#
# EVERY path-carrying var is re-pointed, not just the data dir: the content dir,
# the research/triage/spinoff roots, the ideas file. A single one left pointing
# at real storage is a hole of exactly the same shape.
#
# Done ONCE per process, keyed on a sentinel: this module gets executed twice
# under two names (`conftest` and `tests.conftest`), and a second pass would
# both mint a stray root and re-run the check below against a store that a
# fixture has legitimately re-pointed at its own tmp_path.
_TEST_ROOT = os.environ.get("EXOCORTEX_TEST_ROOT") or ""
_FIRST_PASS = not _TEST_ROOT
if _FIRST_PASS:
    _TEST_ROOT = tempfile.mkdtemp(prefix="exo-test-default-")
    os.environ["EXOCORTEX_TEST_ROOT"] = _TEST_ROOT
    for _var in list(os.environ):
        if _var.startswith("EXOCORTEX_") and (_var.endswith("_DIR") or _var.endswith("_FILE")):
            os.environ[_var] = os.path.join(_TEST_ROOT, _var.lower())
        elif _var == "TULKU_STREAM_ROOT":              # tools/stream's own root
            os.environ[_var] = os.path.join(_TEST_ROOT, "stream")
# The data dir sits one level DOWN inside the root, because several of store's
# other roots are derived as `DATA_DIR.parent / "..."` (triage, research, the
# person summaries). With the data dir AT the root those siblings would land in
# the shared /tmp; nested, the whole family stays inside the throwaway tree.
    os.environ["EXOCORTEX_DATA_DIR"] = os.path.join(_TEST_ROOT, "data")
    os.environ["EXOCORTEX_CONTENT_DIR"] = os.path.join(_TEST_ROOT, "content")
    # The spinoff start-up logs default to /var/tmp, not to a folder derived
    # from the data dir, so they need pointing into the throwaway tree by name.
    os.environ["EXOCORTEX_SPINOFF_KICKOFF_DIR"] = os.path.join(_TEST_ROOT, "spinoff-kickoffs")
    # The local meaning model (semantic.py) defaults to a folder in the home
    # directory. Pointed at an empty folder, no test loads the real model; a
    # test about meaning puts the fake in tests/meaning_fake.py in its place.
    os.environ["EXOCORTEX_MEANING_MODEL_DIR"] = os.path.join(_TEST_ROOT, "meaning-models")

# No test runs as an agent session. EXOCORTEX_CONV_ID is set in every
# Observatory turn, so a suite started from inside one would inherit that
# session's identity — and peermail.send refuses the owner's messages from an
# agent's process. Dropped so a run from a session behaves like the nightly
# cron run; a test that wants an identity sets it with monkeypatch.setenv.
os.environ.pop("EXOCORTEX_CONV_ID", None)

# Turns take one prompt and close their input, the old way, for the whole suite
# (set BEFORE config is imported). The test stubs standing in for the agent read
# their input to the end before answering, so a turn that keeps its input open
# for mid-turn messages would wait on them forever. tests/test_peer_turns.py
# turns it back on with a stub that speaks the streaming format.
os.environ["EXOCORTEX_TURN_STREAM_INPUT"] = "0"

# Kill the store's op counters for the whole suite (set BEFORE store is
# imported): tests hammer the store, and nothing may leak into any data dir —
# not even at interpreter exit (store's atexit flush checks this env too).
# tests/test_store_stats.py re-enables it per test via monkeypatch.
os.environ["EXOCORTEX_STORE_STATS_OFF"] = "1"
# Same idea for the write journal (writelog.py): the suite should never
# capture write events. setdefault (not a direct assignment, unlike the stats
# line above) so a value the environment already carries wins — writelog
# re-checks the env on every call, so tests/test_writelog.py can still turn
# it on per test with monkeypatch.setenv regardless of this default.
os.environ.setdefault("EXOCORTEX_WRITE_LOG_OFF", "1")
# ...and the runtime-utilization sensor (runtime_sensor.py). server.py starts it
# at import, and three test modules import server — which without this leaves a
# background thread running for the rest of the suite, writing a sidecar nobody
# asked for, and quietly makes every later `start()` a no-op that returns True
# while still watching the SKELETON dir. That last one is the nasty half: a test
# that starts the sensor on its own tmp root would look like it succeeded and
# then see none of its own hits. tests/test_runtime_sensor.py re-enables it per
# test with monkeypatch.setenv.
os.environ["EXOCORTEX_RUNTIME_SENSOR"] = "0"

import store  # noqa: E402

# The quarantine, checked rather than assumed — at import, before a single test
# runs. If store resolves ANY root outside the throwaway tree, the suite refuses
# to start: a collection error is cheap, and discovering it from a clobbered
# vault is not. (Only on the first pass — see the sentinel above.)
if _FIRST_PASS:
    for _name in ("DATA_DIR", "CONTENT_DIR", "UPLOAD_DIR", "UPLOAD_ARCHIVE_DIR", "THUMB_DIR",
                  "RECEIPTS_DIR", "RECIPES_DIR",
                  "ARCHIVALS_DIR", "RECORDINGS_DIR",
                  "TRIAGE_DIR", "SPINOFF_DIR", "SPINOFF_KICKOFF_DIR", "PERSON_SKILL_DIR",
                  "RESEARCH_DIR", "RESEARCH_FILER_DIR", "RESEARCH_RUNNER_DIR",
                  "RESEARCH_DEEP_DIR", "RESEARCH_WORKER_DIR", "RESEARCH_DISTILLER_DIR"):
        _root = getattr(store, _name, None)
        if _root is not None and not str(_root).startswith(_TEST_ROOT):
            raise RuntimeError(
                f"test isolation broken: store.{_name} = {_root} is outside the test "
                f"root {_TEST_ROOT}. Refusing to run against real storage.")


# QUARANTINE THE REPO ITSELF, not just the data dir.
#
# worktrees.py cuts real git worktrees and real branches off the real checkout.
# A route test that reaches open_spinoff() (fork-the-work does) will therefore
# CREATE THEM — silently, and with the suite still green, because a stray
# worktree breaks nothing a test asserts. That happened: a full-suite run left
# six worktrees and six agent/ branches in the live repo.
#
# Same reasoning as the data-dir quarantine above, and the same shape: point the
# roots at the throwaway tree for the whole process. A test that genuinely wants
# real git behaviour (tests/test_worktrees.py) builds its own repo in tmp_path
# and monkeypatches these itself, which still works — this is only the floor.
import worktrees  # noqa: E402

worktrees.WORKTREE_ROOT = pathlib.Path(_TEST_ROOT) / "worktrees"
worktrees.SKELETON = pathlib.Path(_TEST_ROOT) / "not-a-repo"

# Same floor for the code-history walker: codestore.default_repos() resolves
# the REAL skeleton checkout (store.BUILD_DIR is this repo, not an env var),
# so any test that reaches rebuild()/update() without passing repos would walk
# hundreds of real commits into its tmp database — slow, and coupled to live
# history. Reads only, so no data is at risk; the floor is speed + isolation.
# Tests that want real git behaviour build scratch repos and pass them in
# explicitly (tests/test_codestore.py), which bypasses this default entirely.
import codestore  # noqa: E402

codestore.default_repos = lambda: ()


# BUILD THE EMPTY DATABASE ONCE, COPY IT PER TEST — a template.
#
# Every store-backed test used to open a brand-new exo.db and climb the whole
# migration ladder (hundreds of CREATEs, then a checkpoint on close): about
# 0.15s, paid again by thousands of tests. Copying a finished file costs about
# 0.003s. The ladder is pure schema — no rung reads the data dir — so a copy
# of one migrated empty database is the same thing the ladder would have built.
#
# The copy happens only at the moment sqlstore would have CREATED the file, so
# a test that builds its own exo.db by hand first (with its own tables) still
# gets exactly what it built, and a test asserting that no database exists
# still sees none. Tests that are about the ladder itself opt out with
# `@pytest.mark.fresh_db` and climb it for real.
import shutil  # noqa: E402
import uuid  # noqa: E402

import sqlstore  # noqa: E402

_REAL_CONNECT = sqlstore._connect
_TEMPLATE_DB = pathlib.Path(_TEST_ROOT) / "db-template" / "exo.db"


def _template_db():
    """The migrated empty database, built on first use in this process."""
    if not _TEMPLATE_DB.exists():
        _TEMPLATE_DB.parent.mkdir(parents=True, exist_ok=True)
        saved = store.DATA_DIR
        store.DATA_DIR = _TEMPLATE_DB.parent
        try:
            _REAL_CONNECT().close()     # the last close checkpoints the WAL into the file
        finally:
            store.DATA_DIR = saved
    return _TEMPLATE_DB


def _connect_from_template():
    """sqlstore._connect, but a missing database starts as a copy of the template.

    Copy to a side file, then hard-link it into place: the link fails if the
    file already exists, so when several threads open a fresh database at once
    exactly one copy lands and nobody ever sees a half-written file."""
    path = sqlstore._db_path()
    if not path.exists():
        side = path.with_name(f".exo.db.{uuid.uuid4().hex}")
        shutil.copyfile(_template_db(), side)
        try:
            os.link(side, path)
        except FileExistsError:
            pass
        finally:
            side.unlink()
    return _REAL_CONNECT()


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "fresh_db: build exo.db through the real migration ladder, not the template")


@pytest.fixture
def data_dir(tmp_path, monkeypatch, request):
    """Point the store at a fresh temp dir for this test only.

    The blob roots have to be re-pointed one by one: each is resolved from its
    own env var AT IMPORT TIME, so moving DATA_DIR alone leaves them aimed at
    the process-wide test root — shared by every test, and therefore a place
    where one test's uploaded file is still sitting when the next one runs.
    """
    if request.node.get_closest_marker("fresh_db") is None:
        # Build the template here, before the test starts any thread. Building
        # it swings store.DATA_DIR over to the template folder for a few
        # seconds; left to first use, a test whose first database open happens
        # on a background thread (a streamed turn) has its own thread read and
        # write files in the template folder meanwhile, and fails only when it
        # is the first store test in the run.
        _template_db()
        monkeypatch.setattr(sqlstore, "_connect", _connect_from_template)
    # Never start a real model call from a test: sending an agent message
    # starts a detached summary call (message_summaries.py), and that would
    # run the real `claude`. A test about the summaries puts its own in.
    import message_summaries
    monkeypatch.setattr(message_summaries, "_detach", lambda message_id: None)
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    # The journal engine (tools/stream/stream.py) is standard-library only and
    # can't see store.DATA_DIR. In this process, its database lookup follows
    # store.DATA_DIR live — so a test that moves DATA_DIR again still has the
    # engine and the store on one database. The stream.py subprocesses that
    # routes/cards.py starts get it by env instead.
    from tools.stream import stream as journal_engine
    monkeypatch.setattr(journal_engine.journaldb, "db_path",
                        lambda content_root=None: pathlib.Path(store.DATA_DIR) / "exo.db")
    monkeypatch.setenv("TULKU_STREAM_DB", str(tmp_path / "exo.db"))
    monkeypatch.setattr(store, "UPLOAD_DIR", tmp_path / "uploads")
    # The uploads archive is the one root where a leak would be silent AND
    # permanent: the sweep only ever moves files INTO it, so a test that
    # resolved the real one would file its fixtures among the owner's photos
    # and still pass. Re-pointed here as well as asserted above.
    monkeypatch.setattr(store, "UPLOAD_ARCHIVE_DIR", tmp_path / "uploads-archive")
    monkeypatch.setattr(store, "RECORDINGS_DIR", tmp_path / "recordings")
    monkeypatch.setattr(store, "THUMB_DIR", tmp_path / ".thumbs")
    return tmp_path


@pytest.fixture
def seed(data_dir):
    """Write a todos.json. Call with no args for empty buckets, or pass a dict."""
    def _seed(data=None):
        store.write("todos", data if data is not None else {
            "now": {"items": []},
            "up_next": {"items": []},
            "later": {"items": []},
            "someday": {"items": []},
            "done": {"items": []},
        })
    return _seed


@pytest.fixture
def client(data_dir):
    """A test client for a minimal app exposing the todo + places routes."""
    from flask import Flask
    from routes import todos, places
    app = Flask(__name__)
    app.config.update(TESTING=True)
    todos.register(app)
    places.register(app)
    return app.test_client()


def read_todos():
    """Read the raw todos.json the routes just wrote (no id back-fill)."""
    return store.read("todos", {})
