"""The ear on her phone: a page she talks into, by holding a button or by
leaving it listening, that reaches the same places the room's ear does —
the journal and the Keeper, the house, and any other conversation the ear
learns (tools/ear/modes.py).

The phone sends sound; this machine turns it into words (ear_hearing.py),
then reads them with the room ear's own rules, so the two ears can't drift
apart:

  tools/ear/wake.py     "hey exo" and a mode's wake phrase ("hi house")
  tools/ear/modes.py    the modes: their names, exit phrases, follow-up time
  tools/ear/draft.py    the close phrases ("send it")
  tools/ear/ear.py      worth_keeping(): a cough or "thanks for watching"
                        is not an entry
  routes/ear.py         receive() and reply(): where a finished entry goes,
                        shared with the room ear's secret doors

The page itself (frontend/src/features/ear/) keeps the timing — when an
entry has gone quiet, how long a mode stays open — the way ear.py's loop
does on the Mac. These doors are behind the normal login, so the phone
needs no secret: she is signed in.

  GET  /api/ear/phone/setup   the modes and timings the page needs; starts
                              the hearing warming up
  POST /api/ear/phone/hear    16-bit sound at 16,000 a second ->
                              {text, worth, kind, words, closes, before, exits}
  POST /api/ear/phone/send    {text, kind, closed_by} -> as /api/ear/heard
  POST /api/ear/phone/reply   {conv, offset, card} -> as /api/ear/reply
  POST /api/ear/phone/delete  {card} -> take a spoken entry back out

Prompt that produced this (technical part): "an ear page for my phone … a
button I can press … listening to me and always on OR with a button I press
and hold and then it sends when I stop pressing it. Either option available.
It lets me access the journal, the spark, the house, whatever, the same as
the ear is being wired up."
"""
from __future__ import annotations

import sys
from pathlib import Path

from flask import jsonify, request

import ear_hearing
from routes import ear

EAR_DIR = Path(__file__).resolve().parent.parent / "tools" / "ear"
if str(EAR_DIR) not in sys.path:
    sys.path.insert(0, str(EAR_DIR))
import draft as drafting   # noqa: E402
import ear as room_ear     # noqa: E402
import modes               # noqa: E402
import wake                # noqa: E402

DEVICE = "phone"
DRAFT_TIMEOUT_SECONDS = 60.0     # the room ear's default: a minute of quiet saves an entry
SOUND_LIMIT_BYTES = 16000 * 2 * 120


def read_words(text: str) -> dict:
    """Everything the page needs to know about one utterance's words, read
    with the room ear's rules. `kind` and `words` are wake.parse's (a mode's
    kind when it opened with "hi house", "command" for "hey exo", else
    "note"); `closes`/`before` say whether it ended with "send it" and what
    came before; `exits` lists the modes the whole utterance ends — its
    own goodbye ("thanks house"), or every mode for "back to journal"."""
    heard = wake.parse(text)
    closes, before = drafting.split_close_phrase(heard.text)
    leaving = [mode.kind for mode in modes.MODES if modes.is_exit(mode, text)]
    return {
        "text": text,
        "worth": room_ear.worth_keeping(text),
        "kind": heard.kind,
        "words": heard.text,
        "closes": closes,
        "before": before,
        "exits": leaving,
    }


def register(app):

    @app.route("/api/ear/phone/setup")
    def ear_phone_setup():
        # Start the hearing loading now, so it's warm by the time she talks.
        try:
            ear_hearing.warm()
        except OSError:
            pass
        return jsonify({
            # What each mode is like (tools/ear/modes.py says it in full):
            # how long it listens after a reply, whether its whole window is
            # its own, whether a silent entry is still sent, how long to wait.
            "modes": [{"kind": mode.kind, "label": mode.label, "follow_up": mode.follow_up,
                       "stays": mode.stays, "send_on_silence": mode.send_on_silence, "wait": mode.wait}
                      for mode in modes.MODES],
            "draft_timeout": DRAFT_TIMEOUT_SECONDS,
            "hearing_ready": ear_hearing.ready(),
        })

    @app.route("/api/ear/phone/hear", methods=["POST"])
    def ear_phone_hear():
        sound = request.get_data(cache=False)
        if not sound or len(sound) % 2 or len(sound) > SOUND_LIMIT_BYTES:
            return jsonify({"error": "bad sound"}), 400
        try:
            text = ear_hearing.hear(sound)
        except ear_hearing.HearingError as exc:
            return jsonify({"error": str(exc)}), 503
        return jsonify(read_words(text))

    @app.route("/api/ear/phone/send", methods=["POST"])
    def ear_phone_send():
        data = request.get_json(silent=True) or {}
        answer, status = ear.receive(data, DEVICE)
        return jsonify(answer), status

    @app.route("/api/ear/phone/reply", methods=["POST"])
    def ear_phone_reply():
        data = request.get_json(silent=True) or {}
        answer, status = ear.reply(data, DEVICE)
        return jsonify(answer), status

    @app.route("/api/ear/phone/delete", methods=["POST"])
    def ear_phone_delete():
        answer, status = ear.delete(request.get_json(silent=True) or {})
        return jsonify(answer), status
