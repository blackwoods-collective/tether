---
name: tether-maintenance
description: "Use for vault git sync, health checks, and nightly loop upkeep."
version: "1.0.0"
author: Tether
platforms: [linux, macos, windows]
---

# Tether Vault Maintenance

## Manual Commit & Push
1. `cd ~/tether/vault && git status -sb`
2. Stage specific modified files (`git add <file>`).
3. Commit with a concise message: `git commit -m "Vault: <summary>"`
4. Push if `origin` is configured: `git push origin HEAD`
5. Verify with `git status -sb` and by comparing `git log main -1 --oneline` vs `git log origin/main -1 --oneline`. Never trust "Everything up-to-date" alone.

## Health Check
Run `~/.hermes/scripts/vault-doctor.py --verbose --strict` after structural vault edits. It checks:
- `tether-boot` payload < 9,200 chars
- Recall v2 `index.db` integrity (0 null vectors, chunk cap <= 1,200 chars)
- `_index.md` coverage at root and branches
- Zero mixed CRLF/LF line endings
- Zero binaries > 5 MB
- `Right now.md` < 28 KB

## Nightly Scripts
- `reflection-extract.py` (2:45am): builds `Reflections/_work/YYYY-MM-DD-reflection-input.md` (and optional peer SSH slot).
- `nightly-sweep.py` (3:30am): rebuilds Recall v2 index and commits/pushes the vault with retry + failure flag.
