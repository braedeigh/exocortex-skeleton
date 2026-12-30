"""scripts/meaning_index.py — the nightly meaning index: a vector per card of
hers, and one per thread and person built from their live tagged cards.

A fake model (tests/meaning_fake.py) stands in, so a vector is just the card's
words; the tests check what goes into each thread's and person's vector as the
cards and their tags change.
"""
from datetime import datetime

import pytest

import personsheets
import semantic
import sqlstore
import store
from journal_seed import journaldb, seed_card
from meaning_fake import install
from scripts import meaning_index


@pytest.fixture
def index(data_dir, tmp_path, monkeypatch):
    install(monkeypatch)
    content = tmp_path / "content"
    (content / "Threads").mkdir(parents=True)
    (content / "people").mkdir()
    (content / "people" / "robin.md").write_text("# Robin\n\nA made-up landlord.\n")
    (content / "Threads" / "the-move.md").write_text(
        "---\nname: The Move\n---\n\n## What it is\nboxes and vans\n")
    (content / "Threads" / "old-garden.md").write_text(
        "---\nname: Old Garden\nstatus: retired\n---\n\n## What it is\ntomatoes compost seedlings\n")
    monkeypatch.setattr(store, "CONTENT_DIR", content)
    conn = sqlstore.open_db()
    # Saved just now, so it can still be deleted (the 24-hour lock).
    seed_card(conn, "2026-03-20.0900b", "packed boxes into the van", tags=["the-move"],
              saved_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    seed_card(conn, "2026-03-21.0900b", "dentist appointment tomorrow")
    seed_card(conn, "2026-03-22.0900k", "the Keeper's own words", who="K")
    yield conn
    conn.close()


def thread_vector(conn, slug):
    slugs, table = semantic.label_vectors(conn, "thread")
    return table[slugs.index(slug)] if slug in slugs else None


def test_a_thread_vector_follows_its_live_tags(index):
    conn = index
    meaning_index.update_card_vectors(conn)
    meaning_index.build_label_vectors(conn)
    before = thread_vector(conn, "the-move")
    assert before @ semantic.embed(["packed boxes into the van"])[0] == pytest.approx(1)
    # Only her cards are embedded.
    assert {row[0] for row in conn.execute("SELECT card_id FROM card_vectors")} == {
        "2026-03-20.0900b", "2026-03-21.0900b"}

    # A new tagged card moves the thread's vector toward its words.
    seed_card(conn, "2026-03-23.0900b", "signed the lease on the new flat", tags=["the-move"])
    assert meaning_index.update_card_vectors(conn) == (1, 0)
    meaning_index.build_label_vectors(conn)
    lease = semantic.embed(["signed the lease on the new flat"])[0]
    assert thread_vector(conn, "the-move") @ lease > before @ lease

    # A tag taken off, and a card deleted, both drop out again.
    journaldb.remove_label(conn, "2026-03-23.0900b", "the-move", "owner", "not the move")
    conn.execute("UPDATE cards SET deleted_at = ?, deleted_by = 'test'"
                 " WHERE id = '2026-03-20.0900b'", (datetime.now().isoformat(),))
    assert meaning_index.update_card_vectors(conn) == (0, 1)
    meaning_index.build_label_vectors(conn)
    # With no tagged card left, the thread is read from its file.
    vans = semantic.embed(["boxes and vans"])[0]
    assert thread_vector(conn, "the-move") @ vans > 0.5
    assert thread_vector(conn, "the-move") @ lease == pytest.approx(0)


def test_a_retired_thread_and_a_person_with_a_sheet_are_indexed(index):
    conn = index
    seed_card(conn, "2026-03-25.0900b", "Robin fixed the sink", tags=["robin"])
    personsheets.add("robin", "cricket:person-sheet",
                     "Who: Robin, landlord\nPronouns: he\nTied to: the flat\nNow: sink fixed\n"
                     "Last contact: 2026-03-25")
    meaning_index.update_card_vectors(conn)
    counts = meaning_index.build_label_vectors(conn)
    assert counts == {"thread": 2, "person": 1}
    assert thread_vector(conn, "old-garden") @ semantic.embed(["compost"])[0] > 0
    slugs, table = semantic.label_vectors(conn, "person")
    # The person's vector carries both the card and the sheet.
    assert table[0] @ semantic.embed(["sink"])[0] > 0
    assert table[0] @ semantic.embed(["landlord"])[0] > 0


def test_an_unchanged_card_is_not_embedded_twice(index):
    conn = index
    assert meaning_index.update_card_vectors(conn) == (2, 0)
    assert meaning_index.update_card_vectors(conn) == (0, 0)
