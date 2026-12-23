"""The fairies page's one endpoint: the cast and how each has been lately.

**What this does, in plain English.** GET /api/fairies hands the page at
/fairies everything it draws: each persona (name, what it is for, how the
owner wants it drawn), when it was last called and how often, a count per day
for the last four weeks, and two small counts about today. All of it is worked
out in `fairycast.py`; this file only serves it, and keeps the answer for a
few seconds so a page that asks every minute costs nothing.

Read-only: nothing here writes. The page asks again every minute, which is
what makes the drawing update itself.

Touches: `fairycast.py`. Drawn by `frontend/src/features/fairies/`.
Tests: `tests/test_fairies.py`.
"""
import time

from flask import jsonify

import fairycast

# A cache that expires after twenty seconds. The page polls once a minute, so
# this only matters when two windows are open; it keeps them from each
# re-reading the chat index.
CACHE_SECONDS = 20
_kept = {"at": 0.0, "answer": None}


def register(app):
    @app.route("/api/fairies")
    def fairies_cast():
        if _kept["answer"] is None or time.monotonic() - _kept["at"] > CACHE_SECONDS:
            _kept["answer"] = fairycast.cast()
            _kept["at"] = time.monotonic()
        return jsonify(_kept["answer"])
