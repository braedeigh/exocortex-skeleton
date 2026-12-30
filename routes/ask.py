"""The Ask page's API — chats, sending, streaming the reply, attached files, and what Ask knows about her.

Plain English: the Ask page (frontend/src/features/ask) is a claude.ai-style
chat. Everything it does goes through here:

    GET    /api/ask/chats?q=               the chat list, newest first (q searches)
    GET    /api/ask/chats/<id>             one chat and its messages
    PATCH  /api/ask/chats/<id>             rename it
    DELETE /api/ask/chats/<id>             delete it (the page confirms first)
    POST   /api/ask/chats                  start an empty chat (the page does this
                                           on the first send or the first attach)
    POST   /api/ask/chats/<id>/send        ask a question
    POST   /api/ask/chats/<id>/retry       write the last reply again
    POST   /api/ask/chats/<id>/edit        change her last question and ask again
    POST   /api/ask/chats/<id>/stop        stop the reply being written
    GET    /api/ask/chats/<id>/stream      the reply's words as they arrive (SSE)
    POST   /api/ask/chats/<id>/uploads     attach a file
    GET    /api/ask/chats/<id>/uploads/<f> show an attached file
    GET    /api/ask/profile, POST          the lines Ask knows about her, and its model

A reply is never written in this process: `_start_reply` hands it to its own
host process (askturn.spawn_host → scripts/ask_turn.py), and the stream
endpoint tails the live file that host writes. So a reload or a worker recycle
only drops the page's connection; the page reconnects with `?from=` and picks
the words up where it left off.

Touches: askstore.py (the data), askturn.py (starting a reply, the live file),
server.py (registration), routes/spa.py (serves /ask), tests/test_ask.py.
"""
import json
import time

from flask import Response, jsonify, request, send_file

import askstore
import askturn

# How the stream endpoint waits: how often it looks for new words, how long a
# silence the connection sits through before a keep-alive line, and the most it
# stays open before letting the page reconnect.
_STREAM_POLL_SEC = 0.05
_KEEPALIVE_SEC = 15
_STREAM_MAX_SEC = 20 * 60
_QUESTION_MAX = 100_000


def _sse(obj):
    return f"data: {json.dumps(obj)}\n\n"


def _chat_or_404(chat_id):
    if not askstore.valid_chat_id(chat_id):
        return None
    return askstore.settle_dead_turn(askstore.get_chat(chat_id))


def _attachments(chat_id, raw):
    """The files she attached, checked against what's really on disk — the
    page's word for a file's kind or name is not trusted."""
    found = []
    for item in raw if isinstance(raw, list) else []:
        file_id = str((item or {}).get("id", "")) if isinstance(item, dict) else ""
        path = askstore.upload_path(chat_id, file_id)
        if path is None:
            continue
        data = path.read_bytes()
        found.append({"id": file_id, "name": str(item.get("name") or file_id)[:120],
                      "kind": askstore.kind_of(path.name, data), "size": len(data)})
    return found


def _start_reply(chat_id, question_id, model, first_turn):
    """Write a reply to the question at `question_id`: an empty reply row
    waiting for words, then its host process. The chat must already be
    claimed (askstore.claim_turn). Returns the reply's id."""
    reply_id = askstore.add_message(chat_id, "assistant", "", status="pending")
    try:
        askturn.spawn_host(chat_id, reply_id, question_id,
                           askstore.resume_point(chat_id, question_id), model, first_turn)
    except Exception as e:
        askstore.finish_reply(reply_id, "", [], None, "error", f"Couldn't start the reply: {e}")
        askstore.release_turn(chat_id)
    return reply_id


def _model_for(chat, asked):
    if asked in askstore.MODEL_CHOICES:
        if asked != chat.get("model"):
            askstore.set_model(chat["id"], asked)
        return asked
    return chat.get("model") or askstore.profile()["model"]


def _chat_payload(chat):
    return {"chat": chat, "messages": askstore.messages(chat["id"])}


def _busy():
    return jsonify({"error": "a reply is still being written"}), 409


def register(app):

    @app.route("/api/ask/chats")
    def ask_chats():
        chats = askstore.list_chats(request.args.get("q"))
        return jsonify({"chats": [
            {k: chat[k] for k in ("id", "title", "updated_at", "running")}
            for chat in chats if chat["title"]]})

    @app.route("/api/ask/chats", methods=["POST"])
    def ask_chat_create():
        chat = askstore.create_chat(model=askstore.profile()["model"])
        return jsonify(_chat_payload(chat))

    @app.route("/api/ask/chats/<chat_id>")
    def ask_chat(chat_id):
        chat = _chat_or_404(chat_id)
        if not chat:
            return jsonify({"error": "no such chat"}), 404
        return jsonify(_chat_payload(chat))

    @app.route("/api/ask/chats/<chat_id>", methods=["PATCH"])
    def ask_chat_rename(chat_id):
        if not _chat_or_404(chat_id):
            return jsonify({"error": "no such chat"}), 404
        title = (request.get_json(silent=True) or {}).get("title")
        if not isinstance(title, str) or not askstore.rename_chat(chat_id, title):
            return jsonify({"error": "a title is needed"}), 400
        return jsonify({"chat": askstore.get_chat(chat_id)})

    @app.route("/api/ask/chats/<chat_id>", methods=["DELETE"])
    def ask_chat_delete(chat_id):
        chat = _chat_or_404(chat_id)
        if not chat:
            return jsonify({"error": "no such chat"}), 404
        # A reply still being written is stopped first, so its host doesn't
        # write into a chat that's gone.
        if chat["running"]:
            askstore.request_stop(chat_id)
        askstore.delete_chat(chat_id)
        return jsonify({"ok": True})

    @app.route("/api/ask/chats/<chat_id>/send", methods=["POST"])
    def ask_send(chat_id):
        chat = _chat_or_404(chat_id)
        if not chat:
            return jsonify({"error": "no such chat"}), 404
        data = request.get_json(silent=True) or {}
        text = str(data.get("text") or "").strip()
        attachments = _attachments(chat_id, data.get("attachments"))
        if not text and not attachments:
            return jsonify({"error": "nothing to send"}), 400
        if len(text) > _QUESTION_MAX:
            return jsonify({"error": "that message is too long"}), 400
        if not askstore.claim_turn(chat_id):
            return _busy()
        first = askstore.last_message(chat_id) is None
        question_id = askstore.add_message(chat_id, "user", text, attachments)
        if first:
            askstore.rename_chat(chat_id, askstore.title_from(text or attachments[0]["name"]),
                                 by_hand=False)
        _start_reply(chat_id, question_id, _model_for(chat, data.get("model")), first)
        return jsonify(_chat_payload(askstore.get_chat(chat_id)))

    @app.route("/api/ask/chats/<chat_id>/retry", methods=["POST"])
    def ask_retry(chat_id):
        return _again(chat_id, None)

    @app.route("/api/ask/chats/<chat_id>/edit", methods=["POST"])
    def ask_edit(chat_id):
        text = str((request.get_json(silent=True) or {}).get("text") or "").strip()
        if not text:
            return jsonify({"error": "nothing to send"}), 400
        return _again(chat_id, text)

    def _again(chat_id, new_text):
        """Retry (new_text None) or Edit: replace everything after her last
        question with a fresh reply, branching from the reply before it."""
        chat = _chat_or_404(chat_id)
        if not chat:
            return jsonify({"error": "no such chat"}), 404
        question = next((m for m in reversed(askstore.messages(chat_id))
                         if m["role"] == "user"), None)
        if question is None:
            return jsonify({"error": "nothing to retry"}), 400
        if not askstore.claim_turn(chat_id):
            return _busy()
        if new_text is not None:
            askstore.edit_message(question["id"], new_text)
        askstore.delete_messages_after(chat_id, question["id"])
        first = question["id"] == askstore.messages(chat_id)[0]["id"]
        _start_reply(chat_id, question["id"], _model_for(chat, None),
                     first and not chat["titled_by_hand"])
        return jsonify(_chat_payload(askstore.get_chat(chat_id)))

    @app.route("/api/ask/chats/<chat_id>/stop", methods=["POST"])
    def ask_stop(chat_id):
        if not _chat_or_404(chat_id):
            return jsonify({"error": "no such chat"}), 404
        askstore.request_stop(chat_id)
        return jsonify({"ok": True})

    @app.route("/api/ask/chats/<chat_id>/stream")
    def ask_stream(chat_id):
        """The reply being written, one SSE frame per piece, read off the live
        file the host writes. `from` skips the pieces a reconnecting page
        already has. Ends with {"t": "end"} once the reply is finished and
        saved — the page then reads the finished chat."""
        if not _chat_or_404(chat_id):
            return jsonify({"error": "no such chat"}), 404
        try:
            skip = max(0, int(request.args.get("from", 0)))
        except (TypeError, ValueError):
            skip = 0
        return Response(_follow(chat_id, skip), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    def _follow(chat_id, skip):
        # A tail -f of the live file: remember how far in we've read, hand
        # over whole lines only, keep a partial one for the next look.
        path = askturn.live_path(chat_id)
        offset, count, partial = 0, 0, ""
        started = last_sent = time.monotonic()
        while time.monotonic() - started < _STREAM_MAX_SEC:
            try:
                with open(path, encoding="utf-8") as live:
                    live.seek(offset)
                    chunk = live.read()
                    offset = live.tell()
            except OSError:
                chunk = None
            if chunk:
                lines = (partial + chunk).split("\n")
                partial = lines.pop()
                frames = []
                for line in lines:
                    if not line.strip():
                        continue
                    count += 1
                    if count > skip:
                        frames.append(line)
                if frames:
                    yield "".join(f"id: {count}\ndata: {line}\n\n" for line in frames)
                    last_sent = time.monotonic()
                if any('"t": "done"' in line for line in frames):
                    yield _sse({"t": "end"})
                    return
            elif chunk is None:
                # No live file: either the host hasn't opened it yet, or the
                # reply is already over.
                chat = askstore.settle_dead_turn(askstore.get_chat(chat_id))
                if not chat or not chat["running"]:
                    yield _sse({"t": "end"})
                    return
            if time.monotonic() - last_sent > _KEEPALIVE_SEC:
                yield ": still here\n\n"
                last_sent = time.monotonic()
            time.sleep(_STREAM_POLL_SEC)
        yield _sse({"t": "reconnect"})

    @app.route("/api/ask/chats/<chat_id>/uploads", methods=["POST"])
    def ask_upload(chat_id):
        if not _chat_or_404(chat_id):
            return jsonify({"error": "no such chat"}), 404
        upload = request.files.get("file")
        if upload is None:
            return jsonify({"error": "no file"}), 400
        try:
            record = askstore.save_upload(chat_id, upload.filename or "file", upload.read())
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(record)

    @app.route("/api/ask/chats/<chat_id>/uploads/<file_id>")
    def ask_upload_file(chat_id, file_id):
        path = askstore.upload_path(chat_id, file_id)
        if path is None:
            return jsonify({"error": "no such file"}), 404
        return send_file(path, download_name=file_id.split("-", 1)[-1], max_age=86400)

    @app.route("/api/ask/profile")
    def ask_profile():
        return jsonify({**askstore.profile(), "models": list(askstore.MODEL_CHOICES)})

    @app.route("/api/ask/profile", methods=["POST"])
    def ask_profile_save():
        saved = askstore.save_profile(request.get_json(silent=True) or {})
        return jsonify({**saved, "models": list(askstore.MODEL_CHOICES)})
