#!/usr/bin/env python3
"""Nightly transcript and vault extract for Tether's Sleep & Reflection loop.

Builds one compact bundle file for an overnight reflection cron to read:
  <vault>/Reflections/_work/<date>-reflection-input.md

Supports optional multi-machine peer session extraction via $HERMES_HOME/node.json
(`peer_ssh` field), writing host-slotted files `slot-<node>-<date>.md` and merging
both hosts chronologically. Silent on success (exit 0).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path.home()
HERMES_HOME = Path(
    os.environ.get(
        "HERMES_HOME",
        str(Path(os.environ.get("LOCALAPPDATA", str(HOME / "AppData/Local"))) / "hermes")
        if os.name == "nt"
        else str(HOME / ".hermes"),
    )
)
DB = Path(os.environ.get("HERMES_STATE_DB", str(HERMES_HOME / "state.db")))
VAULT = Path(os.environ.get("TETHER_VAULT", str(HOME / "tether" / "vault")))
WORK = VAULT / "Reflections" / "_work"

WINDOW_START_HOUR = int(os.environ.get("TETHER_DAY_BOUNDARY_HOUR", "4"))
TRANSCRIPT_CAP = 70_000
PAGE_CAP = 8_000
DECISIONS_CAP = 3_500
DIARY_CAP = 5_000

_PHONE = re.compile(r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.\w+\b")
_DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_SKIP_SESSION_PREFIXES = ("cron-", "scheduled-", "reflection-")
_SKIP_DISPLAY_PREFIXES = ("[plugin", "MEMORY")


def _strip_private(text: str) -> str:
    kept = [ln for ln in text.splitlines() if not (_PHONE.search(ln) or _EMAIL.search(ln))]
    return "\n".join(kept)


def _cap_str(text: str, cap: int, from_tail: bool = False) -> str:
    text = text.strip()
    if len(text) > cap:
        if from_tail:
            tail = text[-cap:]
            text = "... " + (tail.split(" ", 1)[1] if " " in tail else tail)
        else:
            text = text[:cap].rsplit(" ", 1)[0] + " ..."
    return text.strip()


def _read_cap(path: Path, cap: int, from_tail: bool = False) -> str:
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    return _cap_str(text, cap, from_tail=from_tail)


def _section(md: str, heading: str) -> str:
    lines = md.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith(heading):
            start = i
            break
    if start is None:
        return ""
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    return "\n".join(lines[start:end]).strip()


def _compact_right_now(path: Path, now: datetime) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    cutoff_48h = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    out_parts: list[str] = []

    for hdr in ("## State", "## Us (state)"):
        st = _section(raw, hdr)
        if st:
            out_parts.append(_cap_str(st, 1_500))
            break

    pulse = _section(raw, "## Thread pulse")
    if pulse:
        plines = pulse.splitlines()
        bullets = [ln for ln in plines[1:] if ln.startswith("- ")]
        recent = [b for b in bullets if (m := _DATE.search(b[:140])) and m.group(1) >= cutoff_48h]
        if not recent and bullets:
            recent = bullets[:1]
        if recent:
            out_parts.append(_cap_str("## Thread pulse (48h window)\n" + "\n".join(recent), 2_800))

    if not out_parts:
        return _cap_str(raw, 4_000)
    return "\n\n".join(out_parts)


def _latest_prior_reflection(today: datetime) -> str:
    today_name = f"{today:%Y-%m-%d}.md"
    files = sorted(
        f for f in (VAULT / "Reflections").glob("20*-*-*.md")
        if not f.name.startswith("_") and f.name != today_name
    )
    if not files:
        return ""
    return _read_cap(files[-1], PAGE_CAP)


def _format_rows(rows: list[tuple[str, str, str, float]], host_tag: str = "") -> list[tuple[float, str]]:
    items: list[tuple[float, str]] = []
    prefix = f"[{host_tag}] " if host_tag else ""
    for session_id, role, content, ts in rows:
        if any(session_id.startswith(p) for p in _SKIP_SESSION_PREFIXES):
            continue
        content = _strip_private(content).strip()
        if not content or content.startswith(_SKIP_DISPLAY_PREFIXES):
            continue
        when = datetime.fromtimestamp(ts).strftime("%H:%M")
        who = "USER" if role == "user" else "ASSISTANT"
        items.append((float(ts), f"[{when}] {prefix}{who}: {content}"))
    return items


def _local_rows(window_start: float, window_end: float) -> list[tuple[str, str, str, float]]:
    if not DB.exists():
        return []
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute(
            "SELECT session_id, role, content, timestamp FROM messages "
            "WHERE timestamp >= ? AND timestamp < ? AND role IN ('user','assistant') "
            "AND content IS NOT NULL AND content != '' AND active = 1 "
            "ORDER BY timestamp",
            (window_start, window_end),
        ).fetchall()
    finally:
        conn.close()


def _peer_info() -> tuple[str, str]:
    node_file = HERMES_HOME / "node.json"
    if not node_file.exists():
        return ("local", "")
    try:
        data = json.loads(node_file.read_text(encoding="utf-8"))
        return (str(data.get("node_id") or "local"), str(data.get("peer_ssh") or ""))
    except Exception:
        return ("local", "")


def _peer_rows(peer_ssh: str, window_start: float, window_end: float) -> list[tuple[str, str, str, float]]:
    if not peer_ssh:
        return []
    py_script = (
        "import json, os, pathlib, sqlite3\n"
        "p = pathlib.Path(os.environ.get('LOCALAPPDATA', '')) / 'hermes' / 'state.db'\n"
        "if not p.exists():\n"
        "    p = pathlib.Path.home() / '.hermes' / 'state.db'\n"
        "if not p.exists():\n"
        "    print('[]')\n"
        "    raise SystemExit(0)\n"
        "c = sqlite3.connect(f'file:{p.as_posix()}?mode=ro', uri=True)\n"
        "r = c.execute(\n"
        "    \"SELECT session_id, role, content, timestamp FROM messages \"\n"
        "    \"WHERE timestamp >= ? AND timestamp < ? AND role IN ('user','assistant') \"\n"
        "    \"AND content IS NOT NULL AND content != '' AND active = 1 ORDER BY timestamp\",\n"
        f"    ({window_start!r}, {window_end!r}),\n"
        ").fetchall()\n"
        "c.close()\n"
        "print(json.dumps(r))\n"
    )
    for remote_cmd in (
        "python3 -",
        "powershell -NoProfile -Command \"& ($env:LOCALAPPDATA + '\\hermes\\hermes-agent\\venv\\Scripts\\python.exe') -\"",
    ):
        try:
            proc = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", peer_ssh, remote_cmd],
                input=py_script,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip().splitlines()[-1])
                return [(str(a), str(b), str(c), float(d)) for a, b, c, d in data]
        except Exception:
            continue
    return []


def _write_slot(slot_name: str, today: datetime, formatted: list[tuple[float, str]]) -> None:
    if not formatted:
        return
    slot_path = WORK / f"slot-{slot_name}-{today:%Y-%m-%d}.md"
    slot_path.write_text("\n\n".join(txt for _, txt in formatted) + "\n", encoding="utf-8", newline="\n")


def _transcript(window_start: float, window_end: float, today: datetime | None = None) -> str:
    node_id, peer_ssh = _peer_info()
    local_fmt = _format_rows(_local_rows(window_start, window_end))
    peer_fmt = _format_rows(_peer_rows(peer_ssh, window_start, window_end), host_tag=peer_ssh) if peer_ssh else []

    if today is not None:
        WORK.mkdir(parents=True, exist_ok=True)
        _write_slot(node_id, today, local_fmt)
        if peer_ssh and peer_fmt:
            _write_slot(peer_ssh, today, peer_fmt)

    merged = sorted(local_fmt + peer_fmt, key=lambda x: x[0])
    text = "\n\n".join(txt for _, txt in merged)
    if len(text) > TRANSCRIPT_CAP:
        text = text[-TRANSCRIPT_CAP:]
        text = text[text.index("\n\n[") + 2:] if "\n\n[" in text else text
    return text


def _recent_diary_files(now: datetime) -> list[Path]:
    diary_dir = VAULT / "Diary"
    if not diary_dir.is_dir():
        return []
    cutoff = now.timestamp() - 48 * 3600
    recent = [p for p in sorted(diary_dir.rglob("20*-*-*.md")) if p.stat().st_mtime >= cutoff]
    return recent[-2:]


def main() -> int:
    now = datetime.now()
    start = (now - timedelta(days=1)).replace(hour=WINDOW_START_HOUR, minute=0, second=0, microsecond=0)
    end = now.replace(hour=WINDOW_START_HOUR, minute=0, second=0, microsecond=0)

    out = WORK / f"{now:%Y-%m-%d}-reflection-input.md"
    if out.exists():
        return 0
    WORK.mkdir(parents=True, exist_ok=True)

    transcript = _transcript(start.timestamp(), end.timestamp(), today=now)
    if len(transcript) < 400:
        return 0

    prior = _latest_prior_reflection(now)
    parts = [
        "# Reflection input bundle",
        f"# Day window: {start:%Y-%m-%d %H:%M} -> {end:%Y-%m-%d %H:%M} (local)",
        f"# Built: {now:%Y-%m-%d %H:%M}",
        "",
        "## PREVIOUS REFLECTION",
        prior.strip() or "(none yet)",
        "",
        "## DAY TRANSCRIPT",
        transcript,
        "",
    ]

    rn_path = VAULT / "Right now.md"
    if rn_path.is_file():
        parts.append("## RIGHT NOW\n" + _strip_private(_compact_right_now(rn_path, now)))

    dec_path = VAULT / "Decisions log.md"
    if dec_path.is_file():
        parts.append("## DECISIONS LOG\n" + _strip_private(_read_cap(dec_path, DECISIONS_CAP)))

    for dp in _recent_diary_files(now):
        parts.append(f"## DIARY ({dp.stem})\n" + _strip_private(_read_cap(dp, DIARY_CAP, from_tail=True)))

    parts.append("")
    out.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
