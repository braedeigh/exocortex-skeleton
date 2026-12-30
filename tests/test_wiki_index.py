"""The journal's index (/api/wiki/index) — threads grouped by front, people A to Z.

Uses the shared threads fixture vault (a small real set of thread and people
files) with its cards loaded into this test's database, adds cards that wear
both a person and a thread label, and checks the page the way she reads it:
every thread appears exactly once, under its first front; a person shows up
under a thread only through a live card; two people files sharing a first name
stay two people; and the front-page article comes back cut into sections, with
only the links that lead to a real page.
"""
import shutil
from pathlib import Path

import pytest
from flask import Flask

import sqlstore
import store
from routes import entities, wiki_index
from tests.journal_seed import journaldb, seed_card, seed_card_files

FIXTURE_CONTENT = Path(__file__).parent / "fixtures" / "threads" / "content"


ARTICLE = """\
---
title: The Owner
updated: 2026-08-07
checked: 2026-09-01
---

**The Owner** keeps a journal. She knows [[alex-baker|a second Alex]].

A second opening paragraph,
broken across two lines.

## Body
Fronts: health, job

She tracks [[topic-b]] and [[Topic-A]], and once mentioned [[no-such-page]].

## Loose ends

No fronts line here.
"""


@pytest.fixture
def index(tmp_path, monkeypatch, data_dir):
    """Returns a function that fetches the index, over the fixture vault plus:
    a second 'Alex' file, a fronts vocabulary, and cards tying people to threads."""
    content = tmp_path / "content"
    shutil.copytree(FIXTURE_CONTENT, content)
    (content / "people" / "alex-baker.md").write_text("# Alex Baker\n\nA second Alex.\n")
    (content / "wiki").mkdir()
    (content / "wiki" / "me.md").write_text(ARTICLE)
    monkeypatch.setattr(store, "CONTENT_DIR", content)
    store.write_file("fronts.json", {"fronts": [
        {"id": "health", "name": "Health"}, {"id": "job", "name": "Job"}]})
    conn = sqlstore.open_db()
    try:
        seed_card_files(conn, content / "_system" / "data" / "cards")
        seed_card(conn, "2026-08-01.0900b", "alex and topic b", tags=["topic-b", "alex"])
        seed_card(conn, "2026-08-02.0900b", "alex again", tags=["topic-b", "alex"])
        seed_card(conn, "2026-08-03.0900b", "the other alex", tags=["topic-b", "alex-baker"])
        seed_card(conn, "2026-08-04.0900b", "jordan, deleted", tags=["topic-a", "jordan"],
                  deleted_at="2026-08-05 00:00:00")
        seed_card(conn, "2026-08-06.0900b", "jordan, label taken off", tags=["topic-a", "jordan"])
        journaldb.remove_label(conn, "2026-08-06.0900b", "jordan", "test")
        for body in ("the older summary", "the newer summary"):
            conn.execute("INSERT INTO thread_summaries (slug, author, written_at, body, based_on)"
                         " VALUES ('topic-b', 'cricket:test', '2026-08-07 10:00:00', ?, '[]')", (body,))
        conn.commit()
    finally:
        conn.close()
    app = Flask(__name__)
    app.config.update(TESTING=True)
    wiki_index.register(app)
    entities.register(app)
    return lambda: app.test_client().get("/api/wiki/index").get_json()


def _threads_by_slug(data):
    return {thread["slug"]: (front["id"], thread)
            for front in data["fronts"] for thread in front["threads"]}


def test_every_thread_appears_once_under_its_first_front(index):
    data = index()
    listed = [thread["slug"] for front in data["fronts"] for thread in front["threads"]]
    assert sorted(listed) == sorted(path.stem for path in (FIXTURE_CONTENT / "Threads").glob("*.md"))
    placed = _threads_by_slug(data)
    # topic-b lists [health, job]: it sits under health and carries job along.
    assert placed["topic-b"][0] == "health"
    assert placed["topic-b"][1]["also"] == ["job"]
    # A front that isn't in the vocabulary doesn't lose the thread.
    assert placed["broken-thread"][0] == ""
    assert [front["id"] for front in data["fronts"]] == ["health", "job", ""]


def test_people_sit_under_a_thread_only_through_live_cards(index):
    placed = _threads_by_slug(index())
    assert [(person["slug"], person["cards"]) for person in placed["topic-b"][1]["people"]] == [
        ("alex", 2), ("alex-baker", 1)]
    # jordan's only ties to topic-a were a deleted card and a removed label.
    assert placed["topic-a"][1]["people"] == []


def test_people_with_the_same_first_name_stay_separate_and_reachable(index):
    people = {person["slug"]: person for person in index()["people"]}
    assert people["alex"]["name"] == "Alex" and people["alex"]["cards"] == 2
    assert people["alex-baker"]["name"] == "Alex Baker" and people["alex-baker"]["cards"] == 1
    assert [thread["slug"] for thread in people["alex"]["threads"]] == ["topic-b"]
    # A person with a file but no live cards is still listed, with nothing under them.
    assert people["jordan"]["cards"] == 0 and people["jordan"]["threads"] == []
    # The index links to /person/<slug>; that slug has to open the right file.
    assert entities.resolve_person("alex-baker")["name"] == "Alex Baker"
    assert entities.resolve_person("alex")["name"] == "Alex"


def test_article_is_cut_into_sections_and_links_only_to_real_pages(index):
    data = index()
    article = data["article"]
    assert article["title"] == "The Owner" and article["updated"] == "2026-08-07"
    assert article["checked"] == "2026-09-01"
    assert article["lead"] == [
        "**The Owner** keeps a journal. She knows [[alex-baker|a second Alex]].",
        "A second opening paragraph, broken across two lines."]
    assert [(section["heading"], section["fronts"], len(section["paragraphs"]))
            for section in article["sections"]] == [("Body", ["health", "job"], 1), ("Loose ends", [], 1)]
    # The fronts line is an instruction to the page, never shown as prose.
    assert not any("Fronts:" in paragraph for section in article["sections"]
                   for paragraph in section["paragraphs"])
    assert article["links"] == {
        "alex-baker": {"kind": "person", "name": "Alex Baker"},
        "topic-b": {"kind": "thread", "name": "Topic B"},
        "topic-a": {"kind": "thread", "name": "Topic A"},
    }
    # What the article's sections and thread pages nest by: each thread's
    # parents and newest summary ride along in the same read.
    placed = _threads_by_slug(data)
    assert placed["topic-b"][1]["parents"] == ["topic-a"]
    assert placed["topic-b"][1]["summary"] == "the newer summary"
    assert placed["topic-a"][1]["summary"] == ""


def test_no_article_file_means_no_article_and_the_lists_still_work(index, tmp_path):
    (tmp_path / "content" / "wiki" / "me.md").unlink()
    data = index()
    assert data["article"] is None
    assert _threads_by_slug(data)["topic-b"][0] == "health"
