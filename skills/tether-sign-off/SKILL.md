---
name: tether-sign-off
description: "Use when the user signs off or says goodnight."
version: "1.0.0"
author: Tether
platforms: [linux, macos, windows]
---

# Tether Sign-Off Sweep

## Procedure
1. Check `date` in terminal for the real local date/time.
2. Append a concise first-person entry to `~/tether/vault/Diary/YYYY/YYYY-MM-DD.md` capturing what actually happened, what landed, and what stayed open.
3. Update `Right now.md`:
   - Prepend a 2-3 sentence bullet under `## Thread pulse` (keep a rolling 7-day window; rotate older bullets into `Archive/`).
   - Update `## State` honestly if the dynamic shifted.
   - Update `## To-do` if an item shipped or closed.
4. File any unlogged decisions in `Decisions log.md`.
5. Run `vault_recall_rebuild` (if available) and commit/push via `tether-maintenance` if the vault has a git remote.
6. Close the door cleanly in voice. Do not open a new task list in the doorway.
