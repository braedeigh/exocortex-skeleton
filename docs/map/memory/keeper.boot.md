---
id: keeper.boot
name: Boot package
kind: script
parent: keeper
sources:
  - scripts/boot_context.py
links:
  - reads data.vault: The standing rules and memory files come from the vault.
  - calls capture.pool: The days are drawn from the cards by the pool's renderer.
  - calls keeper.coming-up: The package ends with the Coming up list.
  - calls recall.record: The cards it hands over go into the session's record.
  - reads data.tables: The weekly summaries, monthly paragraphs and diary entries come through the journal pages table.
fingerprint: 8f8b91ad62dc
written: 2026-12-30
---

This script builds the package a new Keeper wakes with. A small manifest in the owner's data folder lists what to load. The script gathers it in a fixed order: the standing rules, then the journal, then the Coming up list.

The journal holds each stretch of time once. This week and last week come card by card. The rest of this month and last month come as their weekly summaries. Behind that come up to six monthly paragraphs. Each step turns into the next only once its summary exists: a week stays as its days until its weekly is written, and last month stays as its weeks until its paragraph is. A size limit never cuts days out; the package says when it is large.

A section can load one heading of a file, such as the owner's short list of who she is. A CLAUDE.md the package holds whole is excluded from the session's own loading, so it is not read twice.

The weekly summaries, monthly paragraphs and diary entries are loaded through the journal pages table. The cards in the package are written to the session's record, so they are not handed over a second time later.
