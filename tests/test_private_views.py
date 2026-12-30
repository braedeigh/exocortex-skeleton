"""Tests for private_views.py + routes/private_view.py — files put on the
owner's screen for a few minutes.

What has to hold, and would break without anyone noticing:

  - Files an agent stages reach her page: listed, previewed, fetched whole.
  - Done deletes the files at once; an expired view is gone, files and all,
    the next time anything looks.
  - Nothing is ever written under the data dir (which is backed up to git).
  - A tar stream from another computer can't write outside its view.
  - A visitor reaches none of it, and nothing is cacheable.

Real files in tmp_path; the staging folder is a temp folder too.
"""
import io
import tarfile

import pytest
from flask import Flask, request
from PIL import Image

import private_views
from routes import private_view
from scripts import show_private


@pytest.fixture
def staging(tmp_path, monkeypatch):
    folder = tmp_path / "shm"
    monkeypatch.setenv("EXOCORTEX_PRIVATE_VIEW_DIR", str(folder))
    return folder


@pytest.fixture
def client(staging, data_dir):
    app = Flask(__name__)
    private_view.register(app)
    return app.test_client()


@pytest.fixture
def documents(tmp_path):
    photo = tmp_path / "IMG_4206.png"
    Image.new("RGB", (900, 600), "teal").save(photo)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4 test document\n%%EOF\n")
    return photo, pdf


def _files_under(folder):
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.exists() else []


def test_a_staged_document_reaches_her_page_and_done_deletes_it(client, staging, documents, data_dir,
                                                                monkeypatch):
    photo, pdf = documents
    monkeypatch.setenv("EXOCORTEX_CONV_ID", "2026-12-30.keeper")   # the chat that asked
    before = _files_under(data_dir)
    assert show_private.main(["--label", "Driver's license?", str(photo), str(pdf)]) == 0

    listed = client.get("/api/private-view")
    assert listed.headers["Cache-Control"] == "no-store"
    [view] = listed.get_json()["open"]
    assert view["label"] == "Driver's license?"
    assert view["conv"] == "2026-12-30.keeper"     # so the card shows in that chat
    assert [(i["name"], i["kind"], i["has_thumb"]) for i in view["items"]] == [
        ("IMG_4206.png", "image", True), ("scan.pdf", "pdf", False)]

    thumb = client.get(f"/api/private-view/{view['id']}/0/thumb")
    assert thumb.mimetype == "image/jpeg" and max(Image.open(io.BytesIO(thumb.data)).size) <= 400
    whole = client.get(f"/api/private-view/{view['id']}/1/file")
    assert whole.data == pdf.read_bytes() and whole.headers["Cache-Control"] == "no-store"

    assert client.post(f"/api/private-view/{view['id']}/dismiss").status_code == 200
    assert client.get("/api/private-view").get_json()["open"] == []
    assert _files_under(staging) == []
    assert photo.exists() and pdf.exists()            # the originals are never touched
    assert _files_under(data_dir) == before          # and nothing landed in the backed-up data


def test_an_expired_view_vanishes_with_its_files(client, staging, documents, monkeypatch):
    view = private_views.stage_files([documents[0]], "old", now=1000.0)
    assert private_views.listing(now=1000.0 + 14 * 60)["open"]
    assert private_views.listing(now=1000.0 + 15 * 60)["open"] == []
    assert _files_under(staging) == []
    assert client.get(f"/api/private-view/{view['id']}/0/file").status_code == 404


def test_the_cron_sweep_deletes_what_nobody_looked_at(staging, documents, monkeypatch):
    monkeypatch.setenv("EXOCORTEX_PRIVATE_VIEW_MINUTES", "0")
    private_views.stage_files([documents[1]], "forgotten")
    assert show_private.main(["--sweep"]) == 0
    assert _files_under(staging) == []


def _tar(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("2/escape")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        archive.addfile(link)
    buffer.seek(0)
    return buffer


def test_files_from_another_computer_stay_inside_their_view(client, staging, tmp_path):
    long_name = "A very long book title -- " * 8 + "Archive.pdf"
    stream = _tar([("./0/IMG_1.jpg", b"jpegbytes"), ("./0/thumb.jpg", b"thumbbytes"),
                   ("./0/._IMG_1.jpg", b"finder metadata"), ("3/" + long_name, b"%PDF"),
                   ("1/../../outside.txt", b"nope"), ("/abs/evil.pdf", b"nope"),
                   ("1/Statement.pdf", b"%PDF")])
    view = private_views.stage_tar(stream, "from the Mac")
    names = [item["name"] for item in view["items"]]
    assert names[:2] == ["IMG_1.jpg", "Statement.pdf"] and len(names) == 3
    assert names[2].endswith("Archive.pdf") and len(names[2]) <= 120   # shortened, ending kept
    assert [bool(item["thumb"]) for item in view["items"]] == [True, False, False]
    # Exactly the three files, their previews and the manifest: no "._" side
    # file, nothing from the paths that tried to climb out.
    assert sorted(p.name for p in (staging / view["id"]).iterdir()) == [
        "0.jpg", "0.thumb.jpg", "1.pdf", "2.pdf", "manifest.json"]
    assert client.get(f"/api/private-view/{view['id']}/0/thumb").data == b"thumbbytes"
    assert not (tmp_path / "outside.txt").exists()
    assert all(p.is_relative_to(staging) and not p.is_symlink() for p in staging.rglob("*"))


def test_a_visitor_reaches_none_of_it(staging, documents):
    view = private_views.stage_files([documents[0]], "x")
    app = Flask(__name__)

    @app.before_request
    def as_visitor():
        request.view_mode = "public"

    private_view.register(app)
    visitor = app.test_client()
    assert visitor.get("/api/private-view").status_code == 401
    assert visitor.get(f"/api/private-view/{view['id']}/0/file").status_code == 401
    assert visitor.get(f"/api/private-view/{view['id']}/0/thumb").status_code == 401
    assert visitor.post(f"/api/private-view/{view['id']}/dismiss").status_code == 401
    assert private_views.listing()["open"]


@pytest.mark.parametrize("view_id", ["../shm", "..", "ABCDEF123456", "x" * 12])
def test_a_made_up_view_id_finds_nothing(client, staging, view_id):
    assert client.get(f"/api/private-view/{view_id}/0/file").status_code == 404
