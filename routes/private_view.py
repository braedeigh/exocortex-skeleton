"""private_view.py — the owner's side of private views (private_views.py).

Plain English: an agent has put some files on her screen for a few minutes
(scripts/show_private.py). These endpoints list those views for the orange
card, hand the viewer each preview picture and each file, and let her close a
view, which deletes its files at once.

    GET  /api/private-view                      open views (names, kinds, sizes)
    GET  /api/private-view/<id>/<n>/thumb       one file's preview picture
    GET  /api/private-view/<id>/<n>/file        the file itself
    POST /api/private-view/<id>/dismiss         Done: delete the view now

Owner only, every one, checked here as well as by the login gate, the same
way routes/file_edit.py checks. Every answer says `Cache-Control: no-store`,
so neither the browser nor the app's offline cache keeps a copy past the
view's life (the service worker also skips these paths: frontend/vite.config.ts).

Touches: private_views.py (all the logic), frontend/src/features/privateview/.
"""
from flask import jsonify, request, send_file

import private_views


def _authed():
    # The /api gate already turns away anyone not logged in; checked again here
    # so these can never become reachable through a public-path change.
    return getattr(request, "view_mode", "authed") == "authed"


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def register(app):

    @app.route("/api/private-view", methods=["GET"])
    def private_view_list():
        if not _authed():
            return jsonify({"error": "unauthorized"}), 401
        return _no_store(jsonify(private_views.listing()))

    # Hand one file, or its preview picture, to the viewer.
    # Shown in the page (inline) under its real name, so a save keeps the name.
    @app.route("/api/private-view/<view_id>/<int:number>/<part>", methods=["GET"])
    def private_view_file(view_id, number, part):
        if not _authed():
            return jsonify({"error": "unauthorized"}), 401
        if part not in ("thumb", "file"):
            return jsonify({"error": "not found"}), 404
        try:
            path, mime, name = private_views.file_for(view_id, number, thumb=part == "thumb")
        except private_views.Refused as refusal:
            return _no_store(jsonify({"error": str(refusal)})), refusal.status
        response = send_file(path, mimetype=mime, download_name=name,
                             as_attachment=False, max_age=0, conditional=False, etag=False)
        return _no_store(response)

    @app.route("/api/private-view/<view_id>/dismiss", methods=["POST"])
    def private_view_dismiss(view_id):
        if not _authed():
            return jsonify({"error": "unauthorized"}), 401
        try:
            private_views.dismiss(view_id)
        except private_views.Refused as refusal:
            return jsonify({"error": str(refusal)}), refusal.status
        return jsonify({"ok": True})
