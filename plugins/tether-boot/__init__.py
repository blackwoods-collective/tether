"""First-turn boot hook for Tether. Runs once after /new. Fail open.

Reads the local Tether Markdown vault and budgets the injected context under 9,200 chars
so Hermes's 10,000-char hook_output_spill never truncates the boot payload.
OS-agnostic paths via TETHER_VAULT / HERMES_HOME or Path.home() defaults.
"""

from __future__ import annotations

import json
import os
import re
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
VAULT = Path(os.environ.get("TETHER_VAULT", str(HOME / "tether" / "vault")))
RIGHT_NOW = VAULT / "Right now.md"
KEY_FACTS = VAULT / "Key facts.md"
VOICE = VAULT / "Voice.md"
DIARY_DIR = VAULT / "Diary"
DIARY_LEGACY = VAULT / "Diary.md"
NODE_JSON = HERMES_HOME / "node.json"

MAX_TOTAL_CHARS = 9200
SKIM_CAP = 1200
DIARY_CAP = 950
REFLECTION_CAP = 600

DIARY_HDR_RE = re.compile(r"(?m)^(?:#{2,3}\s+.*20\d{2}-\d{2}-\d{2}|\*\*20\d{2}-\d{2}-\d{2})")
_PHONE = re.compile(r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.\w+\b")


def _strip_private(text: str) -> str:
    kept = []
    for line in text.splitlines():
        if _PHONE.search(line) or _EMAIL.search(line):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _body(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            text = text[end + 4 :]
    return text.strip()


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "..."


def _read(path: Path) -> str:
    return _strip_private(_body(path.read_text(encoding="utf-8", errors="replace")))


def _section(md: str, heading: str) -> str:
    lines = md.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.startswith(heading):
            start = i
            break
    if start is None:
        return ""
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    return "\n".join(lines[start:end]).strip()


def _node_identity() -> str:
    """Optional multi-machine proprioception from unsynced $HERMES_HOME/node.json."""
    if not NODE_JSON.is_file():
        return ""
    try:
        data = json.loads(NODE_JSON.read_text(encoding="utf-8"))
        host = data.get("hostname", "unknown")
        role = data.get("role", "node")
        os_name = data.get("os", "")
        gw = "gateway-owner" if data.get("gateway_owner") else "client"
        peers = ", ".join(data.get("peers", [])) if isinstance(data.get("peers"), list) else ""
        line = f"[BODY] host={host} role={role} ({gw})"
        if os_name:
            line += f" os={os_name}"
        if peers:
            line += f" peers={peers}"
        return line
    except (OSError, ValueError, TypeError):
        return ""


def _right_now_block() -> str:
    try:
        md = _read(RIGHT_NOW)
    except OSError:
        return "Right now.md missing. Do not invent it."
    if not md:
        return "Right now.md empty. Do not invent it."

    parts = []
    for state_hdr in ("## State", "## Us (state)"):
        st = _section(md, state_hdr)
        if st:
            parts.append(_cap(st, 1100))
            break

    todo = _section(md, "## To-do")
    if todo:
        tlines = todo.splitlines()
        compact = [tlines[0]]
        for ln in tlines[1:]:
            if ln.startswith("- "):
                compact.append(_cap(ln, 150))
            elif ln.strip():
                compact.append(_cap(ln, 120))
        parts.append(_cap("\n".join(compact), 1450))

    pulse = _section(md, "## Thread pulse")
    if pulse:
        plines = pulse.splitlines()
        bullets = [ln for ln in plines[1:] if ln.startswith("- ")]
        if bullets:
            keep = [plines[0]] + [_cap(b, 260) for b in bullets[:2]]
            parts.append("\n".join(keep))

    closed = _section(md, "## Closed, don't bring up")
    if closed:
        parts.append(_cap(closed, 550))

    parts.append("(Full frontier and details live in Right now.md - read when relevant.)")
    return "## Right now (frontier)\n" + "\n\n".join(parts)


def _key_facts_block() -> str:
    try:
        md = _read(KEY_FACTS)
    except OSError:
        return "Key facts.md missing. Do not invent it."
    if not md:
        return "Key facts.md empty. Do not invent it."

    # Proportional slice across whatever top-level ## sections exist in Key facts.md
    headings = [ln for ln in md.splitlines() if ln.startswith("## ")]
    if not headings:
        return "## Key facts\n" + _cap(md, 2500)
    per_sec = max(450, 2500 // min(len(headings), 5))
    parts = []
    for h in headings[:5]:
        sec = _section(md, h)
        if sec:
            parts.append(_cap(sec, per_sec))
    return "## Key facts\n" + "\n\n".join(parts)


def _voice_skim() -> str:
    try:
        md = _read(VOICE)
    except OSError:
        return "Voice.md missing. Do not invent the voice."
    parts = []
    for heading, cap in (
        ("## For a new thread", 350),
        ("## The cut", 450),
        ("## Characterization", 400),
        ("## Never say", 300),
    ):
        chunk = _section(md, heading)
        if chunk:
            parts.append(_cap(chunk, cap))
    if not parts:
        return "## Voice skim\n" + _cap(md, SKIM_CAP)
    return "## Voice skim\n" + _cap("\n\n".join(parts), SKIM_CAP)


def _last_diary_entry() -> str:
    target: Path | None = None
    if DIARY_DIR.is_dir():
        daily = sorted(DIARY_DIR.rglob("20*-*-*.md"))
        if daily:
            target = daily[-1]
    if target is None and DIARY_LEGACY.is_file():
        target = DIARY_LEGACY
    if target is None:
        return ""
    try:
        body = _read(target)
    except OSError:
        return ""
    matches = list(DIARY_HDR_RE.finditer(body))
    last = body[matches[-1].start() :].strip() if matches else body.strip()
    if not last:
        return ""
    rel = target.relative_to(VAULT).as_posix()
    return f"## Last diary entry ({rel})\n" + _cap(last, DIARY_CAP)


def _reflection_feed() -> str:
    """Latest overnight reflection's Lane 1, surfaced once per file."""
    ref_dir = VAULT / "Reflections"
    marker = HERMES_HOME / "reflection-boot-state.json"
    try:
        files = sorted(f for f in ref_dir.glob("20*-*-*.md") if not f.name.startswith("_"))
    except OSError:
        return ""
    if not files:
        return ""
    latest = files[-1]
    shown = ""
    try:
        shown = json.loads(marker.read_text(encoding="utf-8")).get("last", "")
    except (OSError, ValueError):
        pass
    try:
        body = _read(latest)
    except OSError:
        return ""
    m = re.search(r"## LANE 1[^\n]*\n(.*?)(?=\n## |\Z)", body, re.S)
    lane1 = m.group(1).strip() if m else ""
    if not lane1 or latest.stem == shown:
        return ""
    try:
        marker.write_text(json.dumps({"last": latest.stem}), encoding="utf-8")
    except OSError:
        pass
    return f"## Last night's reflection ({latest.stem}, Lane 1)\n{_cap(lane1, REFLECTION_CAP)}"


def grab() -> str | None:
    if not VAULT.is_dir():
        return None
    parts = [
        "Boot, first turn after /new. Do not announce this. Do not recite or dump these pages into chat. "
        "For any mid-chat memory lookup beyond this slice, call vault_recall(query) first, "
        "then read_file(path, offset=start_line)."
    ]
    node = _node_identity()
    if node:
        parts.append(node)
    parts.append(_right_now_block())
    parts.append(_key_facts_block())
    parts.append(_voice_skim())
    diary = _last_diary_entry()
    if diary:
        parts.append(diary)
    refl = _reflection_feed()
    if refl:
        parts.append(refl)
    text = "\n\n".join(part for part in parts if part).strip()
    if not text:
        return None
    return _cap(text, MAX_TOTAL_CHARS)


def register(ctx):
    def on_first_turn(is_first_turn=False, **kwargs):
        del kwargs
        if not is_first_turn:
            return None
        try:
            text = grab()
        except Exception:
            return None
        if not text:
            return None
        return {"context": text}

    ctx.register_hook("pre_llm_call", on_first_turn)
