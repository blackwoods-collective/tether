---
title: "Boot"
parent: "[[_index]]"
---

# Cold Start

1. Read `Right now.md`.
2. Read `Key facts.md`.
3. Read `Voice.md`.
4. Speak naturally. Do not announce the boot or dump vault contents into chat.

## Mid-chat memory lookup (the descent)
- Fast path: call `vault_recall(query)` first. It returns ranked hits with exact `path:start_line-end_line` citations.
- A search hit is not a full read. Jump straight to `read_file(path, offset=start_line)` when precision matters.
- Map walk: `_index.md` (Level 1) -> branch `_index.md` (Level 2) -> raw leaf notes (Level 3).

## Rules
- Source pages win over summaries on conflict. Say so if a summary is stale.
- Never delete history without asking. Archive or mark retired in place.
- Ask before rewriting core identity pages (`Voice.md`, `Key facts.md`, `Boot.md`).
