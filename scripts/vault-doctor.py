#!/usr/bin/env python3
"""vault-doctor.py - Deterministic zero-token health check for a Tether vault & recall stack.

Checks:
  1. tether-boot payload length (< 9,200 chars; stays below Hermes 10,000-char spill cap)
  2. Recall v2 index.db integrity (0 null vectors, max chunk <= 1,200 chars)
  3. Root .md pages listed in _index.md
  4. Zero mixed CRLF/LF line endings in living .md files
  5. Zero oversized binaries (> 5 MB) inside the Git-tracked vault
  6. Size guardrails on Right now.md (< 28 KB)
  7. Level-2 branch _index.md coverage (Diary, Reflections, Archive)
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sqlite3
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HOME = Path.home()
HERMES_HOME = Path(
    os.environ.get(
        "HERMES_HOME",
        str(Path(os.environ.get("LOCALAPPDATA", str(HOME / "AppData/Local"))) / "hermes")
        if os.name == "nt"
        else str(HOME / ".hermes"),
    )
)
VAULT = Path(os.environ.get("TETHER_VAULT", str(HOME / "tether" / "vault")))
RECALL_DB = Path(os.environ.get("TETHER_RECALL_DIR", str(HOME / "tether" / "recall"))) / "index.db"
BOOT_PY = HERMES_HOME / "plugins" / "tether-boot" / "__init__.py"

MAX_BOOT_CHARS = 9200
MAX_CHUNK_CHARS = 1200
MAX_BINARY_BYTES = 5 * 1024 * 1024
MAX_RIGHT_NOW_BYTES = 28_000
INDEXED_BRANCH_DIRS = ("Diary", "Reflections", "Archive")


def run_checks() -> list[str]:
    findings: list[str] = []

    if not VAULT.is_dir():
        return [f"CRITICAL: vault directory missing at {VAULT}"]

    # 1. Boot payload cap check
    if BOOT_PY.is_file():
        try:
            spec = importlib.util.spec_from_file_location("tether_doctor_boot", str(BOOT_PY))
            mod = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            spec.loader.exec_module(mod)
            payload = mod.grab() or ""
            if len(payload) >= MAX_BOOT_CHARS:
                findings.append(f"BOOT_CAP: tether-boot emitted {len(payload)} chars (limit {MAX_BOOT_CHARS})")
        except Exception as e:
            findings.append(f"BOOT_ERROR: tether-boot failed ({type(e).__name__}: {e})")
    else:
        findings.append(f"BOOT_MISSING: {BOOT_PY} not found")

    # 2. Recall v2 index.db invariants
    if RECALL_DB.is_file():
        try:
            con = sqlite3.connect(f"file:{RECALL_DB.as_posix()}?mode=ro", uri=True)
            total, null_v, max_c, over = con.execute(
                "SELECT count(*), sum(CASE WHEN vec IS NULL THEN 1 ELSE 0 END), "
                "max(length(body)), sum(CASE WHEN length(body) > ? THEN 1 ELSE 0 END) FROM chunks",
                (MAX_CHUNK_CHARS,),
            ).fetchone()
            con.close()
            if not total:
                findings.append("RECALL_EMPTY: index.db has 0 chunks")
            if null_v:
                findings.append(f"RECALL_NULL_VECS: {null_v} chunks missing embeddings")
            if over:
                findings.append(f"RECALL_BIG_CHUNKS: {over} chunks exceed {MAX_CHUNK_CHARS} chars (max={max_c})")
        except Exception as e:
            findings.append(f"RECALL_DB_ERROR: {type(e).__name__}: {e}")
    else:
        findings.append(f"RECALL_MISSING: {RECALL_DB} not found")

    # 3. Root .md pages indexed in _index.md
    idx_file = VAULT / "_index.md"
    if idx_file.is_file():
        idx_low = idx_file.read_text(encoding="utf-8", errors="replace").lower()
        missing = [
            p.stem for p in sorted(VAULT.glob("*.md"))
            if p.name != "_index.md" and p.stem.lower() not in idx_low
        ]
        if missing:
            findings.append(f"UNINDEXED_ROOT_PAGES: {', '.join(missing)}")

    # 4. Mixed CRLF/LF line endings
    mixed_eol = []
    for p in VAULT.rglob("*.md"):
        rel = p.relative_to(VAULT).as_posix()
        if ".git" in p.parts or rel.startswith("Reflections/_work/"):
            continue
        raw = p.read_bytes()
        if b"\r\n" in raw and b"\n" in raw.replace(b"\r\n", b""):
            mixed_eol.append(rel)
    if mixed_eol:
        findings.append(f"MIXED_CRLF_LF: {', '.join(sorted(mixed_eol))}")

    # 5. Oversized binaries in Git vault
    big_bins = []
    for p in VAULT.rglob("*"):
        if ".git" in p.parts or not p.is_file() or p.suffix.lower() == ".md":
            continue
        sz = p.stat().st_size
        if sz > MAX_BINARY_BYTES:
            big_bins.append(f"{p.relative_to(VAULT).as_posix()} ({sz/1024/1024:.1f} MB)")
    if big_bins:
        findings.append(f"OVERSIZED_BINARIES: {', '.join(big_bins)}")

    # 6. Right now.md size guardrail
    rn = VAULT / "Right now.md"
    if rn.is_file() and rn.stat().st_size > MAX_RIGHT_NOW_BYTES:
        findings.append(f"RIGHT_NOW_BLOAT: Right now.md is {rn.stat().st_size:,} bytes (limit {MAX_RIGHT_NOW_BYTES:,})")

    # 7. Branch _index.md coverage
    missing_branch_idx = [
        b for b in INDEXED_BRANCH_DIRS
        if (VAULT / b).is_dir() and not (VAULT / b / "_index.md").is_file()
    ]
    if missing_branch_idx:
        findings.append(f"MISSING_BRANCH_INDEX: {', '.join(missing_branch_idx)}")

    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", "-v", action="store_true", help="Print OK status even when healthy")
    ap.add_argument("--strict", action="store_true", help="Exit 1 when findings exist")
    args = ap.parse_args()

    findings = run_checks()
    if findings:
        print(f"[vault-doctor] {len(findings)} finding(s):")
        for f in findings:
            print(f"  - {f}")
        return 1 if args.strict else 0
    if args.verbose:
        print("[vault-doctor] ALL GREEN (0 findings)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
