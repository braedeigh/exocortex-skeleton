---
id: mirror.cards
name: Card mirror
kind: module
parent: mirror
sources:
  - cardstore.py
  - scripts/update_cards.py
links:
  - reads data.cards: It reads cards from the tables, and loads any card that exists only as a file.
  - writes data.tables: A card found only as a file is inserted as a row.
fingerprint: d879ea3697a4
written: 2026-12-30
---

This module once copied the card files into the database every hour. The database is the truth now, so the copy is retired. What is left reads one card from the tables for older callers, and loads any card that exists only as a file.
