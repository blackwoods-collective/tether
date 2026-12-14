#!/usr/bin/env python3
"""recall.py - Recall v2: hybrid search (FTS5 porter BM25 + bge-small dense, weighted RRF)
over a local Tether Markdown vault, plus optional Hermes session-store bridge and persistent warm worker mode.

Subcommands:
  build                 incremental cached rebuild: chunks + FTS5 (porter) + normalized embeddings
  update                alias for build
  query "text"          hybrid search with line numbers, breadcrumbs, dates, tiers, diversity cap
  serve                 persistent newline-delimited JSON-RPC worker (keeps ONNX + matrix hot in RAM)

DB: index.db beside this script. Derived index: rebuilt from the pages, never hand-edited.
The pages remain the house of record; source page wins on conflict.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import numpy as np

HOME = Path.home()
VAULT = os.environ.get("TETHER_VAULT", str(HOME / "tether" / "vault"))
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("FASTEMBED_CACHE_PATH", os.path.join(HERE, "models"))
DB = os.path.join(HERE, "index.db")

HERMES_HOME = os.environ.get(
    "HERMES_HOME",
    str(Path(os.environ.get("LOCALAPPDATA", str(HOME / "AppData/Local"))) / "hermes")
    if os.name == "nt"
    else str(HOME / ".hermes"),
)
STATE_DB = os.environ.get("HERMES_STATE_DB", os.path.join(HERMES_HOME, "state.db"))

VENV_PY = (
    str(HOME / "AppData" / "Local" / "hermes" / "hermes-agent" / "venv" / "Scripts" / "python.exe")
    if os.name == "nt"
    else str(HOME / ".hermes" / "hermes-agent" / "venv" / "bin" / "python")
)
_DENSE_FAIL = (
    "[recall] dense layer unavailable ({err}).\n"
    "  Wrong interpreter or missing fastembed. Either run under:\n"
    f"    {VENV_PY}\n"
    "  or launch via recall.cmd, or pass --sparse-only deliberately, or set\n"
    "  RECALL_ALLOW_SPARSE=1 to accept degraded keyword-only output."
)

ARCHIVE_MARK = "Archive"
MAXCHUNK = 1000
OVERLAP = 150
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_THREADS = int(os.environ.get("TETHER_RECALL_THREADS", "4"))
EMBED_BATCH_SIZE = int(os.environ.get("TETHER_RECALL_BATCH", "32"))
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

# Directories and noisy/raw files excluded from indexing
SKIP_DIRS = {".git", ".obsidian", "attachments", "library", "health", "_work"}
SKIP_REL_EXACT = {
    "routines/mail-state.md",
}
SKIP_PREFIXES = (
        "routines/mail-archive-",
)

TIER_WEIGHTS = {
    "canon": 1.18,
    "diary": 1.08,
    "reflection": 1.02,
    "reference": 0.90,
    "archive": 0.82,
}

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
    "he", "her", "here", "him", "his", "how", "i", "if", "in", "into", "is",
    "it", "its", "just", "me", "my", "no", "not", "of", "on", "or", "our",
    "out", "she", "should", "so", "some", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "to", "too", "up", "us", "was",
    "we", "were", "what", "when", "where", "which", "who", "why", "will",
    "with", "would", "you", "your", "about", "after", "before", "between",
}

DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
HDR_RE = re.compile(r"^(#{1,3})\s+(.*)$")


def _dense_permitted() -> bool:
    return os.environ.get("RECALL_ALLOW_SPARSE") == "1"


def _dense_fail(err: str) -> bool:
    if _dense_permitted():
        print(f"[recall] dense layer unavailable ({err}); RECALL_ALLOW_SPARSE=1, sparse only", file=sys.stderr)
        return False
    sys.exit(_DENSE_FAIL.format(err=err))


def _skip_rel(rel: str) -> bool:
    if rel in SKIP_REL_EXACT:
        return True
    for pref in SKIP_PREFIXES:
        if rel.startswith(pref):
            return True
    return False


def _classify(rel: str) -> tuple[str, str]:
    """Return (era, tier) for a vault-relative POSIX path."""
    if rel.startswith(ARCHIVE_MARK + "/"):
        return "archive", "archive"
    if rel.startswith("Diary/"):
        return "living", "diary"
    if rel.startswith("Reflections/"):
        return "living", "reflection"
    if rel.startswith("Reference/"):
        return "living", "reference"
    return "living", "canon"


def iter_md_files():
    for root, dirs, files in os.walk(VAULT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            if not f.endswith(".md"):
                continue
            full = os.path.join(root, f)
            rel = os.path.relpath(full, VAULT).replace("\\", "/")
            if _skip_rel(rel):
                continue
            yield full, rel


def _parse_frontmatter(lines: list[str]) -> tuple[dict[str, str], int]:
    """Parse leading YAML frontmatter blocks (handles stacked blocks + Archive banner).
    Returns (meta_dict, first_body_line_index_0based).
    """
    meta: dict[str, str] = {}
    i = 0
    n = len(lines)
    while i < n:
        while i < n and not lines[i].strip():
            i += 1
        if i >= n:
            break
        if lines[i].strip() == "---":
            end = None
            for j in range(i + 1, min(n, i + 40)):
                if lines[j].strip() == "---":
                    end = j
                    break
            if end is not None:
                for k in range(i + 1, end):
                    m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.+?)\s*$", lines[k])
                    if m:
                        val = m.group(2).strip().strip('"').strip("'")
                        meta.setdefault(m.group(1).lower(), val)
                i = end + 1
                continue
        if lines[i].startswith("> ARCHIVE:"):
            i += 1
            continue
        break
    return meta, i


def _split_long_line(line: str, max_chars: int) -> list[str]:
    if len(line) <= max_chars:
        return [line]
    pieces = []
    cur = line
    while len(cur) > max_chars:
        cut = cur.rfind(". ", 0, max_chars)
        if cut < max_chars // 2:
            cut = cur.rfind(" ", 0, max_chars)
        if cut < max_chars // 3:
            cut = max_chars
        else:
            cut += 1
        pieces.append(cur[:cut].strip())
        cur = cur[max(0, cut - OVERLAP):].strip()
    if cur:
        pieces.append(cur)
    return pieces


def _split_section_lines(sec_lines: list[tuple[int, str]], max_chars: int = MAXCHUNK) -> list[tuple[int, int, str]]:
    """Split a list of (1-based line_no, text) lines into chunks <= max_chars with overlap.
    Splits cleanly on paragraphs, then single lines/bullets, then sentences.
    """
    while sec_lines and not sec_lines[0][1].strip():
        sec_lines = sec_lines[1:]
    while sec_lines and not sec_lines[-1][1].strip():
        sec_lines = sec_lines[:-1]
    if not sec_lines:
        return []

    full_body = "\n".join(t for _, t in sec_lines).strip()
    if len(full_body) <= max_chars:
        return [(sec_lines[0][0], sec_lines[-1][0], full_body)]

    atoms: list[tuple[int, str]] = []
    for ln_no, txt in sec_lines:
        if len(txt) <= max_chars:
            atoms.append((ln_no, txt))
        else:
            for sub in _split_long_line(txt, max_chars):
                atoms.append((ln_no, sub))

    out: list[tuple[int, int, str]] = []
    buf: list[tuple[int, str]] = []
    buf_len = 0

    for ln_no, txt in atoms:
        add_len = len(txt) + (1 if buf else 0)
        if buf and buf_len + add_len > max_chars:
            body = "\n".join(t for _, t in buf).strip()
            if body:
                out.append((buf[0][0], buf[-1][0], body))
            ov: list[tuple[int, str]] = []
            ov_len = 0
            for prev_ln, prev_t in reversed(buf):
                if ov_len + len(prev_t) > OVERLAP and ov:
                    break
                ov.append((prev_ln, prev_t))
                ov_len += len(prev_t) + 1
            ov.reverse()
            if ov and (sum(len(t) + 1 for _, t in ov) + len(txt) > max_chars):
                ov = []
            buf = ov
            buf_len = sum(len(t) + 1 for _, t in buf)
        buf.append((ln_no, txt))
        buf_len += len(txt) + 1

    if buf:
        body = "\n".join(t for _, t in buf).strip()
        if body:
            out.append((buf[0][0], buf[-1][0], body))
    return out


def _extract_date(rel: str, meta: dict[str, str], heading: str, body: str) -> str:
    if meta.get("date") and DATE_RE.search(meta["date"]):
        return DATE_RE.search(meta["date"]).group(1)
    for cand in (rel, heading, body[:180]):
        m = DATE_RE.search(cand)
        if m:
            return m.group(1)
    return ""


def chunk_markdown_file(rel: str, text: str) -> list[dict[str, Any]]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    meta, start_idx = _parse_frontmatter(lines)
    if meta.get("type", "").lower() == "redirect":
        return []

    file_label = meta.get("title") or Path(rel).stem
    stack: dict[int, str] = {}
    sections: list[tuple[str, str, list[tuple[int, str]]]] = []
    cur_heading = ""
    cur_crumb = file_label
    cur_lines: list[tuple[int, str]] = []

    def _flush():
        if cur_lines:
            sections.append((cur_heading, cur_crumb, list(cur_lines)))

    for idx in range(start_idx, len(lines)):
        ln = lines[idx]
        ln_no = idx + 1
        m = HDR_RE.match(ln)
        if m:
            _flush()
            level = len(m.group(1))
            htext = m.group(2).strip()
            stack[level] = htext
            for deeper in [lvl for lvl in list(stack.keys()) if lvl > level]:
                del stack[deeper]
            cur_heading = ln.strip()
            crumb_parts = [file_label] + [stack[k] for k in sorted(stack.keys())]
            cur_crumb = " > ".join(crumb_parts)
            cur_lines = []
        else:
            cur_lines.append((ln_no, ln))
    _flush()

    era, tier = _classify(rel)
    out = []
    for heading, crumb, sec_lines in sections:
        for s_line, e_line, body in _split_section_lines(sec_lines, MAXCHUNK):
            entry_date = _extract_date(rel, meta, heading, body)
            embed_text = f"{crumb}\n{body}"[:1800]
            vec_hash = hashlib.sha1(embed_text.encode("utf-8", errors="replace")).hexdigest()
            out.append({
                "path": rel,
                "era": era,
                "tier": tier,
                "heading": heading,
                "breadcrumb": crumb,
                "start_line": s_line,
                "end_line": e_line,
                "entry_date": entry_date,
                "body": body,
                "embed_text": embed_text,
                "vec_hash": vec_hash,
            })
    return out


def collect() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for full, rel in iter_md_files():
        try:
            text = open(full, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        items.extend(chunk_markdown_file(rel, text))
    return items


def _read_existing_cache(db_path: str) -> tuple[dict[str, bytes], dict[tuple[str, str], bytes]]:
    """Read reusable cached vectors from existing index.db without mutating it."""
    by_hash: dict[str, bytes] = {}
    by_hb: dict[tuple[str, str], bytes] = {}
    if not os.path.isfile(db_path):
        return by_hash, by_hb
    con = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(chunks)").fetchall()}
        if "vec_hash" in cols:
            for vh, h, b, v in con.execute("SELECT vec_hash, heading, body, vec FROM chunks WHERE vec IS NOT NULL"):
                if v:
                    if vh:
                        by_hash[vh] = v
                    by_hb[(h or "", b)] = v
        elif {"heading", "body", "vec"}.issubset(cols):
            for h, b, v in con.execute("SELECT heading, body, vec FROM chunks WHERE vec IS NOT NULL"):
                if v:
                    by_hb[(h or "", b)] = v
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return by_hash, by_hb


def _create_v2_schema(con: sqlite3.Connection) -> None:
    con.executescript("""
    CREATE TABLE IF NOT EXISTS chunks(
      id INTEGER PRIMARY KEY,
      path TEXT NOT NULL,
      era TEXT NOT NULL,
      tier TEXT NOT NULL,
      heading TEXT,
      breadcrumb TEXT,
      start_line INTEGER NOT NULL DEFAULT 1,
      end_line INTEGER NOT NULL DEFAULT 1,
      entry_date TEXT NOT NULL DEFAULT '',
      body TEXT NOT NULL,
      vec_hash TEXT NOT NULL DEFAULT '',
      vec BLOB
    );
    CREATE INDEX IF NOT EXISTS idx_chunks_era_tier ON chunks(era, tier);
    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
      body, breadcrumb, heading, path,
      content='chunks', content_rowid='id',
      tokenize='porter unicode61'
    );
    """)


def _norm_vec_bytes(vec: np.ndarray) -> bytes:
    v = np.asarray(vec, dtype=np.float32)
    n = float(np.linalg.norm(v))
    if n > 1e-9:
        v = v / n
    return v.tobytes()


def build(embed: bool = True, quiet: bool = False, model: Any = None) -> str:
    t0 = time.time()
    by_hash, by_hb = _read_existing_cache(DB) if embed else ({}, {})
    items = collect()

    resolved_vecs: dict[int, bytes] = {}
    missing_idx: list[int] = []
    n_reused = 0
    if embed:
        for i, it in enumerate(items):
            v = by_hash.get(it["vec_hash"])
            if v is None:
                v = by_hb.get((it["heading"] or "", it["body"]))
                if v is not None:
                    v = _norm_vec_bytes(np.frombuffer(v, dtype=np.float32))
            if v is not None:
                resolved_vecs[i] = v
                n_reused += 1
            else:
                missing_idx.append(i)

        if missing_idx:
            try:
                if model is None:
                    from fastembed import TextEmbedding
                    model = TextEmbedding(model_name=EMBED_MODEL, threads=EMBED_THREADS)
                # Dynamic length-bucketing: sort by length so batches have minimal padding waste
                sorted_idx = sorted(missing_idx, key=lambda idx: len(items[idx]["embed_text"]))
                doc_texts = [items[i]["embed_text"] for i in sorted_idx]
                embedded = list(model.embed(doc_texts, batch_size=EMBED_BATCH_SIZE))
                for idx, vec in zip(sorted_idx, embedded):
                    resolved_vecs[idx] = _norm_vec_bytes(vec)
            except Exception as e:
                if not _dense_permitted():
                    sys.exit(_DENSE_FAIL.format(err=f"{type(e).__name__}: {e}"))
                print(
                    f"[recall] embeddings unavailable ({type(e).__name__}: {e}); "
                    "RECALL_ALLOW_SPARSE=1, building sparse-only",
                    file=sys.stderr,
                )
                embed = False

    # Atomic build into temp DB so an interrupted build NEVER wipes live index.db
    tmp_db = DB + ".tmp"
    if os.path.exists(tmp_db):
        os.remove(tmp_db)
    con = sqlite3.connect(tmp_db)
    try:
        _create_v2_schema(con)
        rows = [
            (
                it["path"], it["era"], it["tier"], it["heading"], it["breadcrumb"],
                it["start_line"], it["end_line"], it["entry_date"], it["body"],
                it["vec_hash"], resolved_vecs.get(i) if embed else None,
            )
            for i, it in enumerate(items)
        ]
        con.executemany(
            "INSERT INTO chunks(path, era, tier, heading, breadcrumb, start_line, end_line, "
            "entry_date, body, vec_hash, vec) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
        con.commit()
    finally:
        con.close()
    os.replace(tmp_db, DB)

    n_vec = sum(1 for r in rows if r[10])
    tiers: dict[str, int] = {}
    for it in items:
        tiers[it["tier"]] = tiers.get(it["tier"], 0) + 1
    tier_str = ", ".join(f"{k}={v}" for k, v in sorted(tiers.items()))
    n_files = len({it["path"] for it in items})
    summary = (
        f"[recall v2] built: {len(items)} chunks from {n_files} files ({tier_str}), "
        f"{n_vec} embedded ({n_reused} cached, {len(missing_idx) if embed else 0} new), "
        f"{time.time() - t0:.1f}s"
    )
    if not quiet:
        print(summary)
    return summary


def _tokenize_query(q: str) -> tuple[list[str], list[str]]:
    """Extract clean content tokens and quoted hyphenated phrases for FTS5."""
    phrases: list[str] = []
    for m in re.finditer(r"\b([A-Za-z0-9]+(?:-[A-Za-z0-9]+)+)\b", q):
        parts = [p.lower() for p in m.group(1).split("-") if p]
        if len(parts) >= 2:
            phrases.append('"' + " ".join(parts) + '"')
    raw_tokens = re.findall(r"[A-Za-z0-9]+", q.lower())
    content = [t for t in raw_tokens if len(t) >= 2 and t not in STOPWORDS]
    if not content:
        content = [t for t in raw_tokens if t]
    seen: set[str] = set()
    uniq = []
    for t in content:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq, phrases


def _build_fts_queries(q: str) -> tuple[str, str]:
    """Return (strict_query, relaxed_or_query) safe for SQLite FTS5 MATCH."""
    tokens, phrases = _tokenize_query(q)
    if not tokens:
        return "", ""
    quoted = [f'"{t}"' for t in tokens]
    strict_parts = list(dict.fromkeys(phrases + quoted))
    strict_q = " AND ".join(strict_parts[:6]) if len(strict_parts) <= 6 else " AND ".join(quoted[:5])
    relaxed_q = " OR ".join(list(dict.fromkeys(phrases + quoted)))
    return strict_q, relaxed_q


def _fts_search(con: sqlite3.Connection, match_expr: str, limit: int, era: str | None, tier: str | None) -> list[int]:
    if not match_expr:
        return []
    where = ["chunks_fts MATCH ?"]
    params: list[Any] = [match_expr]
    if era:
        where.append("c.era = ?")
        params.append(era)
    if tier:
        where.append("c.tier = ?")
        params.append(tier)
    params.append(limit)
    sql = (
        "SELECT c.id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
        f"WHERE {' AND '.join(where)} ORDER BY bm25(chunks_fts, 1.0, 2.0, 1.5, 0.8) LIMIT ?"
    )
    try:
        return [r[0] for r in con.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:
        return []


def _recency_multiplier(entry_date: str, today_ord: int) -> float:
    if not entry_date:
        return 1.05
    try:
        d_ord = dt.date.fromisoformat(entry_date).toordinal()
    except ValueError:
        return 1.0
    age = max(0, today_ord - d_ord)
    if age <= 7:
        return 1.12
    if age <= 30:
        return 1.07
    if age <= 90:
        return 1.02
    return 0.98


def _search_sessions(q: str, limit: int = 4) -> list[dict[str, Any]]:
    if not os.path.isfile(STATE_DB):
        return []
    strict_q, relaxed_q = _build_fts_queries(q)
    if not relaxed_q:
        return []
    uri = f"file:{STATE_DB.replace(os.sep, '/')}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        rows = []
        for expr in (strict_q, relaxed_q):
            if not expr:
                continue
            try:
                rows = con.execute(
                    "SELECT s.id, s.title, m.role, m.timestamp, "
                    "snippet(messages_fts, 0, '[', ']', ' ... ', 18) "
                    "FROM messages_fts f "
                    "JOIN messages m ON m.id = f.rowid "
                    "JOIN sessions s ON s.id = m.session_id "
                    "WHERE messages_fts MATCH ? AND m.role IN ('user', 'assistant') "
                    "ORDER BY f.rank LIMIT ?",
                    (expr, limit * 3),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if len(rows) >= limit:
                break
        out = []
        seen_sess: set[str] = set()
        for sid, title, role, ts, snip in rows:
            if sid in seen_sess:
                continue
            seen_sess.add(sid)
            when = ""
            if isinstance(ts, (int, float)):
                try:
                    when = dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    when = str(ts)[:16]
            else:
                when = str(ts or "")[:16].replace("T", " ")
            out.append({
                "session_id": sid,
                "title": title or "(untitled)",
                "role": role,
                "when": when,
                "snippet": re.sub(r"\s+", " ", snip or "")[:280],
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []
    finally:
        con.close()


class RecallEngine:
    """In-memory warm query engine (auto-reloads index.db whenever mtime changes)."""

    def __init__(self) -> None:
        self._model: Any = None
        self._db_mtime: float = -1.0
        self._ids: np.ndarray = np.empty(0, dtype=np.int64)
        self._eras: list[str] = []
        self._tiers: list[str] = []
        self._mat: np.ndarray | None = None
        self._meta: dict[int, tuple[str, str, str, str, str, int, int, str, str]] = {}

    def _get_model(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(model_name=EMBED_MODEL, threads=EMBED_THREADS)
        return self._model

    def _ensure_loaded(self) -> None:
        if not os.path.isfile(DB):
            raise FileNotFoundError(f"index.db missing at {DB}; run recall.py build first")
        mtime = os.path.getmtime(DB)
        if mtime == self._db_mtime and self._meta:
            return
        con = sqlite3.connect(DB)
        try:
            rows = con.execute(
                "SELECT id, path, era, tier, heading, breadcrumb, start_line, end_line, entry_date, body, vec "
                "FROM chunks ORDER BY id"
            ).fetchall()
        finally:
            con.close()
        ids, eras, tiers, vecs = [], [], [], []
        meta: dict[int, tuple[str, str, str, str, str, int, int, str, str]] = {}
        for rid, path, era, tier, heading, crumb, sl, el, edate, body, blob in rows:
            meta[rid] = (path, era, tier, heading or "", crumb or "", sl, el, edate or "", body)
            if blob:
                ids.append(rid)
                eras.append(era)
                tiers.append(tier)
                vecs.append(np.frombuffer(blob, dtype=np.float32))
        self._meta = meta
        self._ids = np.array(ids, dtype=np.int64)
        self._eras = eras
        self._tiers = tiers
        if vecs:
            M = np.vstack(vecs).astype(np.float32, copy=False)
            norms = np.linalg.norm(M, axis=1, keepdims=True)
            if np.any(np.abs(norms - 1.0) > 1e-3):
                M = M / (norms + 1e-9)
            self._mat = M
        else:
            self._mat = None
        self._db_mtime = mtime

    def _dense_top(self, qvec: np.ndarray, limit: int, era: str | None, tier: str | None) -> list[int]:
        if self._mat is None or len(self._ids) == 0:
            return []
        q = qvec / (np.linalg.norm(qvec) + 1e-9)
        sims = self._mat @ q
        if era or tier:
            mask = np.ones(len(self._ids), dtype=bool)
            if era:
                mask &= np.array([e == era for e in self._eras], dtype=bool)
            if tier:
                mask &= np.array([t == tier for t in self._tiers], dtype=bool)
            idxs = np.flatnonzero(mask)
            if len(idxs) == 0:
                return []
            sub_sims = sims[idxs]
            top_local = np.argsort(-sub_sims)[:limit]
            return [int(self._ids[idxs[i]]) for i in top_local]
        order = np.argsort(-sims)[:limit]
        return [int(self._ids[i]) for i in order]

    def search(
        self,
        q: str,
        k: int = 6,
        sparse_only: bool = False,
        era: str | None = None,
        tier: str | None = None,
        include_sessions: bool = False,
        max_per_file: int = 2,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        self._ensure_loaded()
        con = sqlite3.connect(DB)
        try:
            strict_q, relaxed_q = _build_fts_queries(q)
            fts_strict = _fts_search(con, strict_q, 40, era, tier)
            fts_relaxed = _fts_search(con, relaxed_q, 40, era, tier)
        finally:
            con.close()

        weighted_lists: list[tuple[float, list[int]]] = [
            (0.8, fts_strict),
            (1.0, fts_relaxed),
        ]
        mode = "sparse"
        if not sparse_only:
            try:
                model = self._get_model()
                qv = np.array(list(model.embed([QUERY_PREFIX + q])), dtype=np.float32)[0]
                dense_ids = self._dense_top(qv, 40, era, tier)
                weighted_lists.append((1.4, dense_ids))
                mode = "hybrid"
            except Exception as e:
                if _dense_permitted():
                    mode = "sparse-fallback"
                else:
                    raise RuntimeError(_DENSE_FAIL.format(err=f"{type(e).__name__}: {e}")) from e

        scores: dict[int, float] = {}
        for weight, ranks in weighted_lists:
            for r, rid in enumerate(ranks):
                scores[rid] = scores.get(rid, 0.0) + weight / (60.0 + r + 1.0)

        today_ord = dt.date.today().toordinal()
        adjusted: list[tuple[float, int]] = []
        for rid, base_s in scores.items():
            row = self._meta.get(rid)
            if not row:
                continue
            _, _, r_tier, _, _, _, _, edate, _ = row
            mult = TIER_WEIGHTS.get(r_tier, 1.0) * _recency_multiplier(edate, today_ord)
            adjusted.append((base_s * mult, rid))
        adjusted.sort(key=lambda x: -x[0])

        hits: list[dict[str, Any]] = []
        per_file: dict[str, int] = {}
        for final_s, rid in adjusted:
            path, r_era, r_tier, heading, crumb, sl, el, edate, body = self._meta[rid]
            if per_file.get(path, 0) >= max_per_file:
                continue
            per_file[path] = per_file.get(path, 0) + 1
            snippet = re.sub(r"\s+", " ", body)[:320]
            hits.append({
                "path": path,
                "era": r_era,
                "tier": r_tier,
                "heading": heading,
                "breadcrumb": crumb,
                "start_line": sl,
                "end_line": el,
                "date": edate,
                "score": round(final_s, 5),
                "snippet": snippet,
            })
            if len(hits) >= k:
                break

        sessions = _search_sessions(q, limit=4) if include_sessions else []
        ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": True,
            "mode": mode,
            "latency_ms": round(ms, 2),
            "hits": hits,
            "sessions": sessions,
        }


def run_serve() -> None:
    """Persistent newline-delimited JSON-RPC loop for the tether-recall Hermes plugin."""
    engine = RecallEngine()
    try:
        engine._ensure_loaded()
    except Exception:
        pass
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd", "query")
            if cmd == "quit":
                print(json.dumps({"ok": True}), flush=True)
                break
            elif cmd == "build":
                summary = build(embed=not req.get("sparse_only", False), quiet=True, model=engine._model)
                engine._db_mtime = -1.0
                engine._ensure_loaded()
                print(json.dumps({"ok": True, "summary": summary}, ensure_ascii=False), flush=True)
            elif cmd == "query":
                resp = engine.search(
                    q=str(req.get("q", "")),
                    k=int(req.get("k", 6)),
                    sparse_only=bool(req.get("sparse_only", False)),
                    era=req.get("era") or None,
                    tier=req.get("tier") or None,
                    include_sessions=bool(req.get("include_sessions", False)),
                    max_per_file=int(req.get("max_per_file", 2)),
                )
                print(json.dumps(resp, ensure_ascii=False), flush=True)
            else:
                print(json.dumps({"ok": False, "error": f"unknown cmd: {cmd}"}), flush=True)
        except Exception as e:
            print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False), flush=True)


def cli_query(args: argparse.Namespace) -> None:
    engine = RecallEngine()
    try:
        resp = engine.search(
            q=args.q or "",
            k=args.k,
            sparse_only=args.sparse_only,
            era=args.era,
            tier=args.tier,
            include_sessions=args.include_sessions,
            max_per_file=args.max_per_file,
        )
    except RuntimeError as e:
        sys.exit(str(e))
    if args.json:
        print(json.dumps(resp, indent=2, ensure_ascii=False))
        return
    hits = resp["hits"]
    if not hits:
        print("[recall] no hits")
    else:
        for i, h in enumerate(hits, 1):
            dtag = f" ({h['date']})" if h["date"] else ""
            loc = f"{h['path']}:{h['start_line']}-{h['end_line']}"
            print(f"{i}. [{h['tier']}|{h['era']}] {loc} :: {h['breadcrumb']}{dtag}  (score {h['score']:.4f})")
            print(f"   {h['snippet']}")
    if resp["sessions"]:
        print("\n[past sessions]")
        for j, s in enumerate(resp["sessions"], 1):
            print(f"S{j}. [{s['when']}] {s['role']} ({s['title']} | {s['session_id'][:16]})")
            print(f"    {s['snippet']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "update", "query", "serve"])
    ap.add_argument("q", nargs="?", default=None)
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--era", choices=["living", "archive"], default=None)
    ap.add_argument("--tier", choices=["canon", "diary", "reflection", "reference", "archive"], default=None)
    ap.add_argument("--sparse-only", action="store_true")
    ap.add_argument("--include-sessions", action="store_true")
    ap.add_argument("--max-per-file", type=int, default=2)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.cmd == "serve":
        run_serve()
    elif a.cmd in ("build", "update"):
        build(embed=not a.sparse_only)
    else:
        cli_query(a)
