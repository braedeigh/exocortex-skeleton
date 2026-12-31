---
id: helpers.spark
name: Spark
kind: module
parent: helpers
sources:
  - spark_session.py
  - scripts/spark_open.py
links:
  - depends-on helpers.chat: Its chat is a helper chat, started from a seed and reset when it grows too big.
  - writes data.index: It makes Spark's own session on first need.
  - reads data.index: It reads which sessions are waiting on the owner, and the state of each session it handed work to.
  - reads data.mail: It reads the messages Spark sent, to list what it handed on.
  - calls swarms.mail: It passes the owner's words to a session as a message.
  - calls spinoffs.door: It starts a new session when no session is on the work.
fingerprint: 72369c742d5e
written: 2026-12-30
---

Spark is the one chat that stays in the Coding room. The owner talks to it, typed or spoken. It answers, passes her words to a session already on that work, starts a new session, or files the idea in the build log. It never builds. It chooses which model runs each session it starts or sends to build (Fable when she asks or the work is hard), and a builder it sends without naming one runs on its planner's model.

Its seed holds its memory of the build: the sessions waiting on her with their questions, what it handed on and where each stands, the live build log, and the projects. These are rebuilt from the database on every turn.
