---
name: tether-live-write
description: "Use when a conversation turn might belong in the vault."
version: "1.0.0"
author: Tether
platforms: [linux, macos, windows]
---

# Tether Live Write

## When to Write Immediately
- A real decision was made -> prepend one dated line to `Decisions log.md`.
- A durable fact changed (new job, schedule, tool, boundary) -> update `Key facts.md` (dated).
- An active project shipped, stalled, or closed -> update `Right now.md` (move closed items to `## Closed, don't bring up`).

## When NOT to Write
- Casual banter, half-formed brainstorming, or temporary debugging noise.
- Private details the user marked off-limits.
- Raw data dumps (keep the vault lean Markdown; derived indexes and logs stay outside).

## Hygiene
- Keep edits surgical (`patch` over full rewrites).
- After filing meaningful changes, call `vault_recall_rebuild` if you need them searchable in the same session; otherwise the nightly sweep rebuilds automatically.
