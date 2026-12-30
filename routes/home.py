"""The light page's doors: what every light in the home is showing, and a
way to change one light or all of them.

  GET  /api/home/lights              {lights: [{id, kind, label, capabilities,
                                      state: {power, hue, saturation,
                                      brightness, kelvin} | null, reachable}]}
  POST /api/home/lights/<id|all>     any of {power, hue (degrees),
                                      saturation, brightness (0..1),
                                      kelvin, duration_ms}
                                     -> {lights: [...as above, after]}
                                     404 for a light that isn't one, 400 for
                                     a change that isn't one

Behind the normal login gate (not in public_config.PUBLIC_PATHS). The work
is all in home.py; this file only checks what the page sent. The page is
frontend/src/features/home.

Prompt that produced this (technical part): "Dupe the lifx adjuster thingy
as well for a page in the exocortex."
"""
from __future__ import annotations

from flask import jsonify, request

import home

# Each change the page may send, and the range it must fall in.
_NUMBERS = {"hue": (0, 360), "saturation": (0, 1), "brightness": (0, 1), "kelvin": (1000, 10000),
            "duration_ms": (0, 60000)}


def _changes(body):
    """The page's change as home.change() takes it, or None if any part of
    it isn't a change a light can make."""
    if not isinstance(body, dict):
        return None
    changes = {}
    if "power" in body:
        if not isinstance(body["power"], bool):
            return None
        changes["power"] = body["power"]
    for key, (low, high) in _NUMBERS.items():
        if key not in body:
            continue
        value = body[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            return None
        changes[key] = value
    if not any(key != "duration_ms" for key in changes):
        return None
    return changes


def register(app):

    @app.route("/api/home/lights")
    def home_lights():
        return jsonify({"lights": home.lights()})

    @app.route("/api/home/lights/<target>", methods=["POST"])
    def home_light_change(target):
        changes = _changes(request.get_json(silent=True))
        if changes is None:
            return jsonify({"error": "nothing a light can do"}), 400
        if target != "all" and target not in {device["id"] for device in home.devices()}:
            return jsonify({"error": "no such light"}), 404
        return jsonify({"lights": home.change(target, **changes)})
