#!/usr/bin/env python3
"""Tether hands-off installer for Hermes Agent.

Scaffolds a local Markdown vault, installs the tether-boot and tether-recall plugins,
provisions the Recall v2 engine, installs maintenance scripts and core skills, and
stages a first-boot SOUL.md that triggers the 3-pass onboarding interview.

Safe by default: never overwrites an existing SOUL.md or existing vault files unless --force.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent


def default_hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        return Path(local_app) / "hermes"
    return Path.home() / ".hermes"


def find_hermes_venv_python(hermes_home: Path) -> Path | None:
    candidates = [
        hermes_home / "hermes-agent" / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def run(cmd: list[str], dry_run: bool, check: bool = False, env: dict[str, str] | None = None) -> int:
    pretty = " ".join(cmd)
    if dry_run:
        print(f"  [dry-run] {pretty}")
        return 0
    proc = subprocess.run(cmd, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {pretty}")
    return proc.returncode


def copy_tree_safe(src: Path, dst: Path, dry_run: bool, force: bool, today: str) -> tuple[int, int]:
    """Copy directory tree, replacing YYYY-MM-DD placeholders in new .md files. Returns (copied, skipped)."""
    copied = 0
    skipped = 0
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        if "__pycache__" in rel.parts or item.suffix == ".pyc":
            continue
        target = dst / rel
        if item.is_dir():
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)
            continue
        if target.exists() and not force:
            skipped += 1
            continue
        if dry_run:
            print(f"  [dry-run] write {target}")
            copied += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if item.suffix.lower() == ".md":
            text = item.read_text(encoding="utf-8").replace("YYYY-MM-DD", today)
            target.write_text(text, encoding="utf-8", newline="\n")
        else:
            shutil.copy2(item, target)
        copied += 1
    return copied, skipped


def install_deps(py: Path, dry_run: bool) -> None:
    print(f"[deps] Ensuring fastembed + numpy in {py}")
    uv = shutil.which("uv")
    if uv:
        rc = run([uv, "pip", "install", "--python", str(py), "fastembed", "numpy"], dry_run=dry_run)
        if rc == 0:
            return
    run([str(py), "-m", "pip", "install", "fastembed", "numpy"], dry_run=dry_run)


def main() -> int:
    ap = argparse.ArgumentParser(description="Install Tether memory & continuity stack for Hermes Agent.")
    ap.add_argument("--vault", type=Path, default=Path.home() / "tether" / "vault", help="Vault directory (default: ~/tether/vault)")
    ap.add_argument("--recall-dir", type=Path, default=Path.home() / "tether" / "recall", help="Recall engine dir (default: ~/tether/recall)")
    ap.add_argument("--hermes-home", type=Path, default=default_hermes_home(), help="Hermes home dir")
    ap.add_argument("--dry-run", action="store_true", help="Print actions without writing")
    ap.add_argument("--force", action="store_true", help="Overwrite existing vault/SOUL.md files")
    ap.add_argument("--skip-deps", action="store_true", help="Skip installing fastembed/numpy")
    ap.add_argument("--skip-hermes-cli", action="store_true", help="Skip calling `hermes plugins enable`")
    ap.add_argument("--doctor", action="store_true", help="Run vault-doctor health check and exit")
    args = ap.parse_args()

    vault = args.vault.expanduser().resolve()
    recall_dir = args.recall_dir.expanduser().resolve()
    hermes_home = args.hermes_home.expanduser().resolve()
    today = dt.date.today().isoformat()

    env = os.environ.copy()
    env["HERMES_HOME"] = str(hermes_home)
    env["TETHER_VAULT"] = str(vault)
    env["TETHER_RECALL_DIR"] = str(recall_dir)

    if args.doctor:
        doc = hermes_home / "scripts" / "vault-doctor.py"
        if not doc.is_file():
            doc = REPO / "scripts" / "vault-doctor.py"
        return run([sys.executable, str(doc), "--verbose", "--strict"], dry_run=False, env=env)

    print(f"Tether installer")
    print(f"  vault       : {vault}")
    print(f"  recall dir  : {recall_dir}")
    print(f"  hermes home : {hermes_home}")
    if args.dry_run:
        print("  mode        : DRY RUN (no changes written)")
    print()

    # 1. Scaffold vault
    print("[1/6] Scaffolding vault...")
    copied, skipped = copy_tree_safe(REPO / "templates" / "vault", vault, args.dry_run, args.force, today)
    print(f"  vault files: {copied} written, {skipped} existing preserved")
    if not (vault / ".git").exists():
        run(["git", "init", "-q", "-b", "main", str(vault)], dry_run=args.dry_run)

    # 2. Install Recall v2 engine
    print("[2/6] Installing Recall v2 engine...")
    if not args.dry_run:
        recall_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "engine" / "recall.py", recall_dir / "recall.py")
    else:
        print(f"  [dry-run] copy engine/recall.py -> {recall_dir / 'recall.py'}")

    # 3. Install plugins
    print("[3/6] Installing Hermes plugins (tether-boot, tether-recall)...")
    for pname in ("tether-boot", "tether-recall"):
        src_p = REPO / "plugins" / pname
        dst_p = hermes_home / "plugins" / pname
        c, _ = copy_tree_safe(src_p, dst_p, args.dry_run, force=True, today=today)
        print(f"  plugin {pname}: {c} file(s) installed -> {dst_p}")

    # 4. Install maintenance scripts + core skills
    print("[4/6] Installing maintenance scripts and 6 core skills...")
    c_scripts, _ = copy_tree_safe(REPO / "scripts", hermes_home / "scripts", args.dry_run, force=True, today=today)
    c_skills, _ = copy_tree_safe(REPO / "skills", hermes_home / "skills" / "tether", args.dry_run, force=True, today=today)
    print(f"  scripts: {c_scripts} installed; skills: {c_skills} installed")

    # 5. Stage first-boot SOUL.md (never clobber existing unless --force)
    print("[5/6] Staging onboarding SOUL.md...")
    soul_dst = hermes_home / "SOUL.md"
    if soul_dst.exists() and not args.force:
        print(f"  existing {soul_dst} preserved (pass --force to replace; or run `tether-onboarding` skill manually)")
    elif args.dry_run:
        print(f"  [dry-run] write {soul_dst}")
    else:
        hermes_home.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "templates" / "SOUL.onboarding.md", soul_dst)
        print(f"  wrote first-boot {soul_dst}")

    # 6. Enable plugins + provision deps + build initial Recall index
    print("[6/6] Enabling plugins and building initial Recall index...")
    hermes_bin = shutil.which("hermes")
    if not args.skip_hermes_cli and hermes_bin:
        for pname in ("tether-boot", "tether-recall"):
            run([hermes_bin, "plugins", "enable", pname], dry_run=args.dry_run, env=env)
    elif not args.skip_hermes_cli:
        print("  note: `hermes` not found on PATH; run `hermes plugins enable tether-boot tether-recall` after install.")

    venv_py = find_hermes_venv_python(hermes_home) or Path(sys.executable)
    if not args.skip_deps:
        install_deps(venv_py, dry_run=args.dry_run)

    if not args.dry_run and (recall_dir / "recall.py").is_file():
        rc = run([str(venv_py), "-E", str(recall_dir / "recall.py"), "build"], dry_run=False, env=env)
        if rc != 0:
            print("  warning: initial recall build failed (you can retry later with `recall.py build`).")

    print("\nTether installation complete.")
    print("Next step: open Hermes (`hermes`) and say 'hi' to start the 3-pass onboarding interview.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
