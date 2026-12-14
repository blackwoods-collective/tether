#!/usr/bin/env python3
"""Nightly vault sweep for Tether.

1. Incrementally rebuilds the local Recall v2 index (index.db).
2. Commits and pushes vault changes (if a git remote 'origin' is configured).
Silent on success (exit 0); writes a failure flag in the vault and exits 2 on push failure.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime

VAULT = os.environ.get("TETHER_VAULT", os.path.expanduser("~/tether/vault"))
FLAG = os.path.join(VAULT, "Sweep needs attention.md")
EXCLUDES = [":!*.zip", ":!*.ZIP"]
RECALL_DIR = os.environ.get("TETHER_RECALL_DIR", os.path.expanduser("~/tether/recall"))
RECALL_PY = os.path.join(RECALL_DIR, "recall.py")
RECALL_FLAG = os.path.join(VAULT, "Recall index needs attention.md")
RECALL_LOG = os.path.join(RECALL_DIR, "last-build.log")

_DEDICATED_VENV_PY = (
    os.path.expanduser("~/AppData/Local/hermes/hermes-agent/venv/Scripts/python.exe")
    if os.name == "nt"
    else os.path.expanduser("~/.hermes/hermes-agent/venv/bin/python")
)
VENV_PY = _DEDICATED_VENV_PY if os.path.isfile(_DEDICATED_VENV_PY) else sys.executable


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", VAULT, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def recall_rebuild() -> bool:
    if not os.path.isfile(RECALL_PY):
        return True
    ok = True
    try:
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
        }
        r = subprocess.run(
            [VENV_PY, "-E", RECALL_PY, "build"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1800,
            check=False,
            env=clean_env,
        )
        with open(RECALL_LOG, "w", encoding="utf-8") as f:
            f.write((r.stdout or "") + "\n" + (r.stderr or ""))
        ok = r.returncode == 0
    except Exception as e:
        ok = False
        try:
            with open(RECALL_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n[launcher] {type(e).__name__}: {e}\n")
        except OSError:
            pass

    if ok:
        try:
            os.remove(RECALL_FLAG)
        except OSError:
            pass
    else:
        tail = ""
        try:
            with open(RECALL_LOG, encoding="utf-8", errors="replace") as f:
                tail = "\n".join(f.read().splitlines()[-6:])
        except OSError:
            pass
        with open(RECALL_FLAG, "w", encoding="utf-8") as f:
            f.write(
                "# Recall index rebuild failed - " + datetime.now().strftime("%Y-%m-%d %H:%M") + "\n\n"
                "recall.py build exited nonzero. Last log lines:\n" + (tail or "(no log)") + "\n"
            )
    return ok


def main() -> int:
    recall_rebuild()

    if not os.path.isdir(os.path.join(VAULT, ".git")):
        return 0

    git("add", "-A", "--", ".", *EXCLUDES)
    staged = git("diff", "--cached", "--name-only", check=False).stdout.strip()
    if not staged:
        return 0

    note = " (recovering from earlier push failure)" if os.path.isfile(FLAG) else ""
    changed = ", ".join(sorted({os.path.basename(p) for p in staged.splitlines()})[:6])
    if len(changed) > 120:
        changed = changed[:117] + "..."
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    msg = f"vault sweep {stamp} - {changed or 'updates'}{note}"

    git("commit", "-m", msg, check=False)

    has_origin = bool(git("remote", "get-url", "origin", check=False).stdout.strip())
    if not has_origin:
        return 0

    push_ok = False
    for _ in range(3):
        git("push", "origin", "HEAD", check=False)
        local = git("rev-parse", "HEAD", check=False).stdout.strip()
        remote = (
            git("rev-parse", "origin/HEAD", check=False).stdout.strip()
            or git("rev-parse", "origin/main", check=False).stdout.strip()
        )
        if local and local == remote:
            push_ok = True
            break
        time.sleep(90)

    if push_ok:
        if os.path.isfile(FLAG):
            git("rm", "-q", "--cached", FLAG, check=False)
            try:
                os.remove(FLAG)
            except OSError:
                pass
            git("commit", "-m", f"vault sweep {datetime.now().strftime('%Y-%m-%d')} - recovered, flag cleared", check=False)
            git("push", "origin", "HEAD", check=False)
        return 0

    short = git("rev-parse", "--short", "HEAD", check=False).stdout.strip() or "?"
    with open(FLAG, "w", encoding="utf-8") as f:
        f.write(
            "# Push failure - " + datetime.now().strftime("%Y-%m-%d %H:%M") + "\n\n"
            f"Nightly sweep committed {short} locally but could not push after 3 attempts.\n"
            "Next run will retry. Check network and git remote auth:\n"
            f'  git -C "{VAULT}" push origin HEAD\n'
        )
    git("add", FLAG, check=False)
    git("commit", "-m", f"vault sweep {datetime.now().strftime('%Y-%m-%d')} - PUSH FAILED, flag set", check=False)
    print("vault sweep: push failed after 3 attempts, flag set in vault", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
