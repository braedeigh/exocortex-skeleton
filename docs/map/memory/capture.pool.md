---
id: capture.pool
name: Card pool and views
kind: module
parent: capture
sources:
  - tools/stream/stream.py
links:
  - writes data.cards: Every card is made, tagged, edited and deleted here.
  - generates data.vault: A day's page is drawn again from the cards after each new card.
fingerprint: 00d5ade0f1f5
written: 2026-12-30
---

The pool is the journal: one row per thing said, in the cards table of the database. This module is its one writer. It makes a card, tags it, links it, edits it and deletes it.

A card can be edited or deleted for 24 hours after it is saved, then it is locked. A later thought becomes a new card linked to the old one. An edit keeps the old words in a log.

The module also draws the views from the cards, such as the page for one day. It still writes a copy of each card as a file, but nothing reads those files back.
