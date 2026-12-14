# Multi-Machine Setup (Full Hybrid over Tailscale + Syncthing)

Tether runs great on a single machine. When you want a 24/7 home hub (Linux/macOS) plus a roaming laptop or tablet (Windows/macOS/Linux), follow these four rules so the two installs never fight:

## 1. Single Gateway Owner
- Only the 24/7 hub runs `hermes gateway` (owning messaging platforms, cron jobs, git sweeps, and nightly reflection).
- On roaming clients, **uninstall** the gateway service (`hermes gateway uninstall`) rather than merely disabling it, and disable any messaging platform plugins on the client.

## 2. Syncthing over Tailscale (Four Folders)
Bind Syncthing strictly to Tailscale `100.x.y.z` addresses (no public relays). Sync:
1. `~/tether/vault`
2. `~/tether/recall`
3. `$HERMES_HOME/memories`
4. `$HERMES_HOME/skills`

**Never sync `$HERMES_HOME/state.db`** (hot SQLite WAL files corrupt under concurrent sync).

### Required `.stignore` files

`~/tether/vault/.stignore`:
```
.git
.obsidian/workspace*.json
.obsidian/plugins/obsidian-git/data.json
*.sync-conflict-*
```
(The 24/7 hub is the sole git writer.)

`~/tether/recall/.stignore`:
```
*.db-journal
*.db-wal
last-build.log
models/
```

`$HERMES_HOME/memories/.stignore`:
```
*.tmp
*.lock
```

`$HERMES_HOME/skills/.stignore`:
```
__pycache__
.DS_Store
.usage.json
.usage.json.lock
.bundled_manifest
*.sync-conflict-*
```

## 3. Proprioception (`$HERMES_HOME/node.json`)
Copy `templates/node.json.example` to `$HERMES_HOME/node.json` on each machine (unsynced). `tether-boot` injects `[BODY] host=... role=...` on turn 1 so your agent always knows which box it is running on.

## 4. Two-Machine Session Reflection
Set `"peer_ssh": "<ssh-alias>"` in the hub's `node.json` with key-based SSH over Tailscale. `reflection-extract.py` automatically pulls the roaming client's recent `state.db` messages (read-only, fail-soft if asleep) and merges both machines chronologically into the nightly reflection bundle.
