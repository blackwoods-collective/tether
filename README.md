# Tether

A living memory house, hybrid recall engine, and self-maintaining continuity stack for [Hermes Agent](https://hermes-agent.nousresearch.com).

Tether gives your agent a local Markdown vault it owns, a sub-50ms hybrid BM25 + semantic search engine, a budgeted first-turn boot hook, an overnight reflection and backup loop, and a conversational onboarding interview that builds its identity and voice from a real conversation instead of blank templates.

## Two-step setup

Prerequisite: [Hermes Agent](https://hermes-agent.nousresearch.com) installed and configured with your model provider.

### 1. Install Tether

```bash
git clone https://github.com/blackwoods-collective/tether.git
cd tether
python3 install.py
```

The installer:
- Scaffolds a local Markdown vault (`~/tether/vault` by default, or pass `--vault /path/to/vault`) with anti-rot structure and git initialized.
- Installs and enables two Hermes plugins: `tether-boot` (first-turn frontier + voice skim) and `tether-recall` (`vault_recall` + `vault_recall_rebuild` tools).
- Installs the local Recall v2 engine (`BAAI/bge-small-en-v1.5` via ONNX + SQLite FTS5) into `~/tether/recall`.
- Installs 3 maintenance scripts (`nightly-sweep.py`, `reflection-extract.py`, `vault-doctor.py`) and 6 core operating skills.
- Drops a temporary first-boot `SOUL.md` (never overwriting an existing one without `--force`).

### 2. Open Hermes and say "hi"

On first launch, your agent sees the onboarding trigger and runs a 3-pass conversational interview:
1. **Life & frontier** — schedule, privacy lines, active projects -> drafts `Key facts.md` and `Right now.md`.
2. **Voice & friction** — what annoys you about stock AI, peer vs assistant framing, how you want pushback -> drafts `Voice.md` and `SOUL.md`.
3. **Live calibration** — 3 short test prompts to tune the voice until it sounds right, then builds the initial Recall index and hands you a clean `/new`.

## Architecture

- **Vault (`~/tether/vault`)** — Pure Markdown, git-tracked, Obsidian-compatible. The files are the house of record; derived indexes never win on conflict.
- **Boot hook (`tether-boot`)** — Injects a compact (<9,200 char) slice of `Right now.md`, `Key facts.md`, `Voice.md`, latest `Diary` entry, and unread overnight reflection on turn 1 after `/new`.
- **Recall v2 (`tether-recall`)** — Persistent warm JSON-RPC worker running weighted Reciprocal Rank Fusion over SQLite FTS5 (porter BM25) and local ONNX embeddings (`bge-small-en-v1.5`), with line-level citations and optional Hermes `state.db` session search.
- **Maintenance loop** — `reflection-extract.py` bundles each day's transcript (plus optional SSH peer sessions), `nightly-sweep.py` rebuilds the recall index and commits/pushes the vault with retry flags, and `vault-doctor.py` enforces size caps, index coverage, and line-ending hygiene.

## Installer options

```bash
python3 install.py --dry-run              # Preview every action without writing
python3 install.py --vault ~/my-vault     # Custom vault location
python3 install.py --doctor               # Run vault-doctor health check
python3 install.py --skip-deps            # Skip pip/uv fastembed install
```

## Multi-machine setup

Tether defaults to a single machine. For a 24/7 hub + roaming laptop/tablet setup over Tailscale + Syncthing (single gateway owner, shared vault/recall/skills/memories, cross-machine reflection slots), see `docs/multi-machine-syncthing.md`.

## License

MIT
