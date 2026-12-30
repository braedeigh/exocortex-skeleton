"""The Projects room's data — what was built when, by project.

**What this is, in plain English.** Three read-only doors behind the Terrain's
Projects room (frontend/src/features/terrain/TerrainProjectsView.tsx). The
numbers are worked out in projecthistory.py; this file only serves them:

    GET /api/observatory/terrain/projects            every project, month by month
    GET /api/observatory/terrain/projects/<id>       one project close up
    GET /api/observatory/terrain/projects/together   ?path= the files that change with a file

OWNER ONLY, all of it: they name files, sessions and build-log items. None of
these paths is in public_config.PUBLIC_PATHS, and each also refuses a visitor
and a public mirror by itself, the way routes/terrain_builds.py does.

Touches: projecthistory.py (the numbers), routes/terrain.py (`_visitor`),
config.py (`public_only`), tests/test_project_history.py.
"""
from flask import abort, jsonify, request

import config
import projecthistory
from routes import terrain


def register(app):

    def _owner_only():
        """Refuse a visitor: a 404 for anyone who isn't the owner, and on a
        public mirror."""
        if terrain._visitor() or config.public_only():
            abort(404)

    @app.route("/api/observatory/terrain/projects")
    def terrain_projects():
        _owner_only()
        return jsonify(projecthistory.overview())

    @app.route("/api/observatory/terrain/projects/together")
    def terrain_projects_together():
        _owner_only()
        path = (request.args.get("path") or "").strip()
        if not path:
            return jsonify({"error": "path required"}), 400
        found = projecthistory.together(path)
        if found is None:
            return jsonify({"error": "git has never seen that file"}), 404
        return jsonify(found)

    @app.route("/api/observatory/terrain/projects/<project_id>")
    def terrain_project(project_id):
        _owner_only()
        found = projecthistory.project(project_id)
        if found is None:
            return jsonify({"error": "no such project"}), 404
        return jsonify(found)
