"""private_views.py — files put on the owner's screen for a few minutes, then gone.

What this is, in plain English: an agent has found a file she asked for (a
photo of a document on her other computer, say) and needs to show it to her
without ever looking at it itself. It runs scripts/show_private.py, which
puts the files here as one "view": a folder with the files, small preview
pictures, and a manifest (a label, each file's name, kind and size, when it
was made, when it expires, which session asked). An orange card on her page
opens the view; she can save a file to her phone, and Done deletes it all.

The rules this file is built around:

  - The files live in memory-backed storage (config.private_view_dir(),
    /dev/shm on Linux), NEVER in the data dir and never in the store or the
    database. The data dir is committed to git every hour, so anything put
    there would be copied off this machine for good.
  - A view lives config.private_view_minutes() minutes (15 by default), or
    until she presses Done, whichever comes first. Every list or fetch sweeps
    expired views first, and a cron'd `show_private.py --sweep` catches the
    ones nobody looks at.
  - Nothing here returns a file's contents to an agent. The agents' door
    prints an id and a count; only the owner-only routes hand out the bytes.

Touches: config.py (where and how long), routes/private_view.py (the
owner's endpoints), scripts/show_private.py (the agents' door),
frontend/src/features/privateview/ (the card and the viewer).

Prompt that produced it: "I want a /spinoff where I can tell Claude to like,
pull up my drivers license picture or like whatever document from my
computer and send it to my phone or otherwise display it."
"""
import json
import os
import re
import shutil
import tarfile
import time
import uuid
from pathlib import Path

import config

MANIFEST = "manifest.json"
# The most files one view may hold, and the most bytes all views together may
# hold: they sit in RAM.
MAX_ITEMS = 20
MAX_TOTAL_BYTES = 300 * 1024 * 1024
# Longest side of a preview picture made here, in pixels.
THUMB_PIXELS = 400

_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                ".gif": "image/gif", ".webp": "image/webp", ".heic": "image/heic"}
_OTHER_TYPES = {".pdf": "application/pdf", ".txt": "text/plain"}


class Refused(Exception):
    """This view can't be staged or found. The message is safe to show."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def root():
    return Path(config.private_view_dir())


def _ensure_root():
    folder = root()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    return folder


def _kind(name):
    suffix = Path(name).suffix.lower()
    if suffix in _IMAGE_TYPES:
        return "image", _IMAGE_TYPES[suffix]
    if suffix == ".pdf":
        return "pdf", _OTHER_TYPES[".pdf"]
    return "other", _OTHER_TYPES.get(suffix, "application/octet-stream")


def _safe_name(name, fallback):
    """A file name with no folders in it and nothing odd, for the saved copy."""
    base = os.path.basename(str(name).replace("\\", "/")).strip()
    base = re.sub(r"[\x00-\x1f/]", "", base).lstrip(".")
    if not base:
        return fallback
    # Shortened from the middle, so a long name keeps its start and its end
    # (the ".pdf", and often the part that tells two files apart).
    if len(base) > 120:
        base = base[:80] + "…" + base[-39:]
    return base


def _make_thumb(source, target):
    """A small JPEG of an image, or False when it can't be made (a PDF, a
    format Pillow doesn't read). The viewer shows an icon then."""
    try:
        from PIL import Image, ImageOps
        with Image.open(source) as picture:
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((THUMB_PIXELS, THUMB_PIXELS))
            picture.convert("RGB").save(target, "JPEG", quality=80)
        os.chmod(target, 0o600)
        return True
    except Exception:
        Path(target).unlink(missing_ok=True)
        return False


def _total_bytes():
    folder = root()
    if not folder.is_dir():
        return 0
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


# Make one view from items already sitting in a scratch folder.
# Each item is (main file, preview picture or None). The scratch folder must be
# inside root() so the move is a rename in RAM, never a copy across disks.
def _finish(scratch, items, label, conv_id, now):
    if not items:
        raise Refused("no files to show")
    if len(items) > MAX_ITEMS:
        raise Refused(f"at most {MAX_ITEMS} files in one view")
    view_id = uuid.uuid4().hex[:12]
    folder = root() / view_id
    entries = []
    for number, (main, thumb, name) in enumerate(items):
        kind, mime = _kind(name)
        thumb_name = None
        if thumb is not None:
            thumb_name = f"{number}.thumb.jpg"
            os.replace(thumb, scratch / thumb_name)
        elif kind == "image" and _make_thumb(main, scratch / f"{number}.thumb.jpg"):
            thumb_name = f"{number}.thumb.jpg"
        stored = f"{number}{Path(name).suffix.lower()}"
        os.replace(main, scratch / stored)
        os.chmod(scratch / stored, 0o600)
        entries.append({"n": number, "name": name, "kind": kind, "mime": mime,
                        "size": (scratch / stored).stat().st_size,
                        "file": stored, "thumb": thumb_name})
    manifest = {"id": view_id, "label": (label or "").strip()[:200] or "Files",
                "conv": conv_id or "", "created": now,
                "expires": now + config.private_view_minutes() * 60,
                "items": entries}
    (scratch / MANIFEST).write_text(json.dumps(manifest))
    os.chmod(scratch / MANIFEST, 0o600)
    os.replace(scratch, folder)   # the view appears whole, or not at all
    return manifest


def _scratch():
    folder = _ensure_root() / f".staging-{uuid.uuid4().hex[:12]}"
    folder.mkdir(mode=0o700)
    return folder


# Stage files that are on this machine. Each is copied into RAM (the original
# is left where it is).
def stage_files(paths, label="", conv_id="", now=None):
    now = now or time.time()
    sweep(now)
    sources = [Path(path) for path in paths]
    for source in sources:
        if not source.is_file():
            raise Refused(f"not a file: {source}", 404)
    if _total_bytes() + sum(source.stat().st_size for source in sources) > MAX_TOTAL_BYTES:
        raise Refused("too much is on screen already; close a view first", 413)
    scratch = _scratch()
    try:
        items = []
        for number, source in enumerate(sources):
            copy = scratch / f"in-{number}"
            shutil.copyfile(source, copy)
            items.append((copy, None, _safe_name(source.name, f"file-{number}")))
        return _finish(scratch, items, label, conv_id, now)
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise


# Stage files arriving as a tar stream (from another computer, over ssh).
# The stream holds one folder per item; in each folder, `thumb.jpg` is the
# preview picture if there is one and the other file is the item itself.
# Only plain files are taken out, each by its bare name, so a stream can never
# write outside the scratch folder or plant a link.
def stage_tar(stream, label="", conv_id="", now=None):
    now = now or time.time()
    sweep(now)
    scratch = _scratch()
    try:
        groups = {}
        budget = MAX_TOTAL_BYTES - _total_bytes()
        with tarfile.open(fileobj=stream, mode="r|*") as archive:
            for member in archive:
                if not member.isfile() or member.name.startswith("/"):
                    continue
                parts = [part for part in member.name.replace("\\", "/").split("/")
                         if part not in ("", ".")]
                if len(parts) != 2 or ".." in parts:
                    continue
                folder_name, file_name = parts
                # macOS tar adds "._name" side files holding Finder metadata.
                if file_name.startswith("._"):
                    continue
                budget -= member.size
                if budget < 0:
                    raise Refused("too much is on screen already; close a view first", 413)
                slot = groups.setdefault(folder_name, {})
                if len(groups) > MAX_ITEMS:
                    raise Refused(f"at most {MAX_ITEMS} files in one view")
                target = scratch / f"in-{len(os.listdir(scratch))}"
                with archive.extractfile(member) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
                os.chmod(target, 0o600)
                if file_name == "thumb.jpg":
                    slot["thumb"] = target
                elif "main" in slot:
                    target.unlink()   # one file per folder; a second one is dropped
                else:
                    slot["main"] = (target, _safe_name(file_name, f"{folder_name}"))
        items = []
        for folder_name in sorted(groups):
            slot = groups[folder_name]
            if "main" not in slot:
                continue
            main, name = slot["main"]
            items.append((main, slot.get("thumb"), name))
        return _finish(scratch, items, label, conv_id, now)
    except tarfile.TarError:
        shutil.rmtree(scratch, ignore_errors=True)
        raise Refused("the files arrived broken")
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise


def _manifest(folder):
    try:
        return json.loads((folder / MANIFEST).read_text())
    except (OSError, ValueError):
        return None


# Delete every view that has expired, and anything half-made or unreadable.
# A scratch folder older than a minute is a stage that died midway.
def sweep(now=None):
    now = now or time.time()
    folder = root()
    if not folder.is_dir():
        return 0
    removed = 0
    for child in folder.iterdir():
        if child.name.startswith(".staging-"):
            stale = now - child.stat().st_mtime > 60
        else:
            manifest = _manifest(child) if child.is_dir() else None
            stale = manifest is None or manifest.get("expires", 0) <= now
        if stale:
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed += 1
    return removed


def _public(manifest):
    """What the page is told about a view: never where the files are kept.
    `conv` is the session that asked, so its chat can show the card."""
    return {"id": manifest["id"], "label": manifest["label"], "conv": manifest.get("conv", ""),
            "created": manifest["created"], "expires": manifest["expires"],
            "items": [{"n": item["n"], "name": item["name"], "kind": item["kind"],
                       "mime": item["mime"], "size": item["size"],
                       "has_thumb": bool(item["thumb"])} for item in manifest["items"]]}


def listing(now=None):
    """Open views, oldest first."""
    sweep(now)
    folder = root()
    if not folder.is_dir():
        return {"open": []}
    views = [_manifest(child) for child in folder.iterdir()
             if child.is_dir() and not child.name.startswith(".")]
    views = sorted((view for view in views if view), key=lambda view: view["created"])
    return {"open": [_public(view) for view in views]}


def _view(view_id, now=None):
    sweep(now)
    if not _ID_RE.match(view_id or ""):
        raise Refused("no such view", 404)
    manifest = _manifest(root() / view_id)
    if manifest is None:
        raise Refused("no such view (it may have expired)", 404)
    return manifest


def file_for(view_id, number, thumb=False, now=None):
    """(path, mime type, name) of one item, or its preview picture. An image
    without a preview is its own preview."""
    manifest = _view(view_id, now)
    item = next((entry for entry in manifest["items"] if entry["n"] == number), None)
    if item is None:
        raise Refused("no such file", 404)
    folder = root() / view_id
    if thumb:
        if item["thumb"]:
            return folder / item["thumb"], "image/jpeg", item["name"]
        if item["kind"] != "image":
            raise Refused("no preview for this file", 404)
    return folder / item["file"], item["mime"], item["name"]


def dismiss(view_id):
    """She pressed Done: delete the view and its files now."""
    _view(view_id)
    shutil.rmtree(root() / view_id, ignore_errors=True)
