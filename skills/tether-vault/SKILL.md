---
name: tether-vault
description: "Use when searching, reading, or filing in the Tether vault."
version: "1.0.0"
author: Tether
platforms: [linux, macos, windows]
---

# Tether Vault Operations

## Fast Path (Mid-Chat Lookup)
1. Call `vault_recall(query)` first. It runs hybrid BM25 + semantic search and returns ranked hits with exact `path:start_line-end_line` citations.
2. A search hit is NOT a full read. Jump straight to `read_file(path, offset=start_line)` when precision matters.
3. Use `include_sessions=true` when searching past Hermes conversations alongside the vault.

## Map Walk (Structural Browsing)
- Level 0: `Boot.md`
- Level 1: `_index.md` (one line per domain)
- Level 2: branch `_index.md` (`Diary/_index.md`, `Reflections/_index.md`, `Archive/_index.md`)
- Level 3: leaf notes (raw house of record)

## Filing Rules
- Short, durable facts -> `Key facts.md` (dated).
- Decisions -> one dated line at the top of `Decisions log.md` (keep the reason verbatim).
- Active projects & rolling 7-day pulse -> `Right now.md` (never grow duplicate logs here).
- First-person session notes -> `Diary/YYYY/YYYY-MM-DD.md`.
- Never delete history without explicit permission. Archive or mark retired in place.
- Ask before rewriting core identity pages (`Voice.md`, `Key facts.md`, `Boot.md`).
