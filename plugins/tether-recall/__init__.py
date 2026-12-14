"""tether-recall Hermes plugin: native vault_recall and vault_recall_rebuild tools.

Bridges Hermes to Tether's Recall v2 engine via a persistent warm JSON-RPC worker
subprocess so the ONNX embedding model and normalized vector matrix stay hot in RAM.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

HOME = Path.home()
RECALL_DIR = Path(os.environ.get("TETHER_RECALL_DIR", str(HOME / "tether" / "recall")))
RECALL_PY = RECALL_DIR / "recall.py"
INDEX_DB = RECALL_DIR / "index.db"

_DEFAULT_VENV_PY = (
    HOME / "AppData" / "Local" / "hermes" / "hermes-agent" / "venv" / "Scripts" / "python.exe"
    if os.name == "nt"
    else HOME / ".hermes" / "hermes-agent" / "venv" / "bin" / "python"
)


def _worker_python() -> str:
    env_py = os.environ.get("TETHER_RECALL_PYTHON")
    if env_py and Path(env_py).is_file():
        return env_py
    if _DEFAULT_VENV_PY.is_file():
        return str(_DEFAULT_VENV_PY)
    return sys.executable


def _clean_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
    }
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class _WarmWorker:
    """Persistent single-process JSON-RPC client to `recall.py serve`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

    def _ensure_started(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        py = _worker_python()
        cmd = [py, "-E", "-X", "utf8", str(RECALL_PY), "serve"]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=_clean_env(),
            creationflags=creationflags,
        )
        return self._proc

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None:
                        if self._proc.stdin:
                            self._proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                            self._proc.stdin.flush()
                        self._proc.wait(timeout=3)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                self._proc = None

    def call(self, payload: dict[str, Any], timeout_s: float = 60.0) -> dict[str, Any]:
        del timeout_s
        with self._lock:
            for attempt in range(2):
                proc = self._ensure_started()
                try:
                    assert proc.stdin is not None and proc.stdout is not None
                    proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    if not line:
                        err = ""
                        try:
                            if proc.stderr:
                                err = proc.stderr.read(800)
                        except Exception:
                            pass
                        proc.kill()
                        self._proc = None
                        if attempt == 0:
                            continue
                        return {"ok": False, "error": f"recall worker exited unexpectedly: {err.strip()}"}
                    return json.loads(line)
                except Exception as e:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    self._proc = None
                    if attempt == 0:
                        continue
                    return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            return {"ok": False, "error": "recall worker failed after retry"}


_WORKER = _WarmWorker()
atexit.register(_WORKER.stop)

TOOLSET = "tether_recall"

VAULT_RECALL_SCHEMA: Dict[str, Any] = {
    "name": "vault_recall",
    "description": (
        "Hybrid BM25 + semantic search over the local Tether Markdown vault "
        "(canon, daily Diary/YYYY/YYYY-MM-DD.md entries, Reflections, Reference, and Archive), "
        "with optional Hermes past-session search. Returns ranked hits with exact file paths, "
        "line ranges (start_line-end_line), heading breadcrumbs, dates, and snippets. "
        "A search hit is NOT a full read: follow up with read_file(path, offset=start_line)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Natural-language question or keywords to search the vault for.",
            },
            "k": {
                "type": "integer",
                "description": "Number of vault hits to return (default 6, max 20).",
                "default": 6,
            },
            "era": {
                "type": "string",
                "enum": ["living", "archive"],
                "description": "Optional era filter: 'living' or 'archive'.",
            },
            "tier": {
                "type": "string",
                "enum": ["canon", "diary", "reflection", "reference", "archive"],
                "description": "Optional tier filter for targeted lookup.",
            },
            "sparse_only": {
                "type": "boolean",
                "description": "Skip dense semantic embeddings and run instant BM25 keyword search only.",
                "default": False,
            },
            "include_sessions": {
                "type": "boolean",
                "description": "Also search Hermes past conversations (state.db messages_fts).",
                "default": False,
            },
            "max_per_file": {
                "type": "integer",
                "description": "Maximum chunks returned from any single file (default 2).",
                "default": 2,
            },
        },
        "required": ["query"],
    },
}

VAULT_RECALL_REBUILD_SCHEMA: Dict[str, Any] = {
    "name": "vault_recall_rebuild",
    "description": (
        "Incrementally rebuild the Tether Vault hybrid recall index (index.db) after vault edits. "
        "Reuses cached embeddings for unchanged chunks so rebuilds finish in ~0.3-5 seconds."
    ),
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
    },
}


def _check_available() -> bool:
    return RECALL_PY.is_file()


def _format_result(resp: dict[str, Any]) -> str:
    if not resp.get("ok"):
        return json.dumps({"error": resp.get("error", "unknown recall error")}, ensure_ascii=False)
    lines = []
    ms = resp.get("latency_ms", 0)
    mode = resp.get("mode", "hybrid")
    hits = resp.get("hits", [])
    sessions = resp.get("sessions", [])
    lines.append(f"[vault_recall {mode} | {len(hits)} vault hits | {ms:.1f}ms]")
    for i, h in enumerate(hits, 1):
        date_tag = f" ({h['date']})" if h.get("date") else ""
        loc = f"{h['path']}:{h['start_line']}-{h['end_line']}"
        head = h.get("breadcrumb") or h.get("heading") or "(top)"
        lines.append(f"{i}. [{h['tier']}|{h['era']}] {loc} :: {head}{date_tag}  (score {h['score']:.4f})")
        lines.append(f"   {h['snippet']}")
    if not hits:
        lines.append("No vault hits.")
    if sessions:
        lines.append("")
        lines.append(f"[past sessions | {len(sessions)} hits]")
        for j, s in enumerate(sessions, 1):
            lines.append(f"S{j}. [{s['when']}] {s['role']} ({s['title']} | {s['session_id'][:16]})")
            lines.append(f"    {s['snippet']}")
    return "\n".join(lines)


def _handle_vault_recall(args: dict[str, Any], **kw: Any) -> str:
    del kw
    q = str(args.get("query", "")).strip()
    if not q:
        return json.dumps({"error": "query must be non-empty"})
    k = max(1, min(int(args.get("k", 6)), 20))
    payload = {
        "cmd": "query",
        "q": q,
        "k": k,
        "era": args.get("era") or None,
        "tier": args.get("tier") or None,
        "sparse_only": bool(args.get("sparse_only", False)),
        "include_sessions": bool(args.get("include_sessions", False)),
        "max_per_file": max(1, min(int(args.get("max_per_file", 2)), 10)),
    }
    resp = _WORKER.call(payload)
    return _format_result(resp)


def _handle_vault_recall_rebuild(args: dict[str, Any], **kw: Any) -> str:
    del args, kw
    resp = _WORKER.call({"cmd": "build"}, timeout_s=600.0)
    if not resp.get("ok"):
        return json.dumps({"error": resp.get("error", "rebuild failed")}, ensure_ascii=False)
    return resp.get("summary", "rebuild complete")


def register(ctx: Any) -> None:
    ctx.register_tool(
        name=VAULT_RECALL_SCHEMA["name"],
        toolset=TOOLSET,
        schema=VAULT_RECALL_SCHEMA,
        handler=_handle_vault_recall,
        check_fn=_check_available,
        emoji="🔮",
    )
    ctx.register_tool(
        name=VAULT_RECALL_REBUILD_SCHEMA["name"],
        toolset=TOOLSET,
        schema=VAULT_RECALL_REBUILD_SCHEMA,
        handler=_handle_vault_recall_rebuild,
        check_fn=_check_available,
        emoji="🔄",
    )
