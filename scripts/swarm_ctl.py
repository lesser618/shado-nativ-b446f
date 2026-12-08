#!/usr/bin/env python3
"""Shadow Swarm v2.5 (Kepler + Antigravity) native CLI: validate, budget, context-pack, diff-pack, sanitize, handoff, SQLite state, memos, sprints, ADRs, runs, repos, hooks, and doctor."""

from __future__ import annotations

import argparse
import ast
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / ".shadow" / "state.db"
DEFAULT_ADR_DIR = ROOT / "docs" / "adr"
TOKEN_CAPS = {"AGENTS.md": 265, "agent": 300, "skill": 180}
ALLOWED_TOOLS = {"view_file", "grep_search", "find_by_name", "list_dir", "write_to_file", "run_command"}
READ_ONLY_TOOLS = {"view_file", "grep_search", "find_by_name", "list_dir"}
ALLOWED_MODELS = {"pro", "flash", "flash_lite", "inherit"}
VALID_KINDS = ("dev", "creative", "decision")
VALID_ROLES = ("partner", "muse", "builder")
FORBIDDEN_DEPS = ("supa" + "base", "cloud" + "flare")
FORBIDDEN_ALLOWLIST = {"AGENTS.md", "README.md", "scripts/swarm_ctl.py"}
REQUIRED_AGENTS = ("shadow-partner.md", "muse.md", "builder.md")
REQUIRED_SKILLS = ("dev-loop", "creative-sprint")
CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
HUNK_NEW_RE = re.compile(r"\+(\d+)(?:,\d+)?\s+@@")
ADR_FILE_RE = re.compile(r"^(\d+)-.*\.md$")
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("secret-sk", re.compile(r"(?<![A-Za-z0-9])" + "sk" + r"-[A-Za-z0-9_-]{3,}")),
    ("secret-ghp", re.compile("ghp" + r"_[A-Za-z0-9]*")),
    ("secret-google", re.compile("AI" + r"za[A-Za-z0-9_-]*")),
    ("secret-private-key", re.compile(r"BEGIN (?:[A-Z0-9]+ )?PRIVATE " + "KEY")),
    ("secret-password", re.compile(r"(?i)\b" + "pass" + r"word\s*=")),
    ("secret-api-key", re.compile(r"(?i)\b" + "api_" + r"key\s*=")),
)
DEFERRED_MARKER_RE = re.compile(r"(?:#|//|/\*)\s*" + "TO" + r"DO\b|\b" + "FIX" + r"ME\b")
_SANITIZE_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "sk"
    + r"(?:-[A-Za-z0-9_-]{3,}|_(?:live|test)_[A-Za-z0-9_-]{3,})"
    + r"|gh[pousr]"
    + r"_[A-Za-z0-9_-]{3,}"
    + r"|github_pat_[A-Za-z0-9_]{6,}"
    + r"|AI"
    + r"za[A-Za-z0-9_-]{3,}"
    + r")|(?i:\bBearer\s+[A-Za-z0-9._~+/=-]{4,})"
    + r"|-----BEGIN (?:[A-Z0-9]+ )?PRIVATE "
    + r"KEY-----"
    + r"|(?i:\b(?:"
    + "api_"
    + "key|"
    + "pass"
    + r"word)\s*[:=]\s*(?:[\"'][^\"']+[\"']|[^\s,;]+))"
)
_SANITIZE_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SANITIZE_WEALTH_RE = re.compile(
    r"(?i)\b(?:private[\s-]+clients?|rsus?|centurion|(?:high[\s-]+)?net[\s-]+worth)\b"
)
_SANITIZE_AMOUNT_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:wire(?:\s+transfer)?|balance)\b(?:\s*(?:is|of|:|=))?\s*(?:USD\s*)?\$?\s*\d[\d,]*(?:\.\d+)?(?:\s?[KkMmBbTt]\b|\s?(?:thousand|million|billion)\b)?(?:\s*USD\b)?"
    r"|\bUSD\s*\$?\s*\d[\d,]*(?:\.\d+)?(?:\s?[KkMmBbTt]\b|\s?(?:thousand|million|billion)\b)?"
    r"|\$\s?\d[\d,]*(?:\.\d+)?(?:\s?[KkMmBbTt]\b|\s?(?:thousand|million|billion)\b)?(?:\s*USD\b)?"
    r"|\b\d[\d,]*(?:\.\d+)?(?:\s?[KkMmBbTt])?\s*USD\b"
    r")"
)
_SANITIZE_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"
    r"|(?<!\w)\+\d{1,3}[-.\s]\d{2,4}[-.\s]\d{3,4}[-.\s]\d{3,4}\b"
)
_SANITIZE_ACCOUNT_RE = re.compile(
    r"\b\d{3}-\d{2}-\d{4}\b"
    r"|\b\d{4}[-\s]\d{4}[-\s]\d{4}[-\s]\d{4}\b"
    r"|(?i:\b(?:account|acct|routing|iban|ssn)\s*(?:no\.?|number|#|:|=)?\s*(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{3,24}\b)"
    r"|(?<![A-Za-z0-9.-])\d{8,19}(?![A-Za-z0-9.-])"
)
SANITIZE_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("secret", _SANITIZE_SECRET_RE, "[REDACTED_SECRET]"),
    ("email", _SANITIZE_EMAIL_RE, "[REDACTED_EMAIL]"),
    ("wealth", _SANITIZE_WEALTH_RE, "[REDACTED_WEALTH]"),
    ("amount", _SANITIZE_AMOUNT_RE, "[REDACTED_AMOUNT]"),
    ("phone", _SANITIZE_PHONE_RE, "[REDACTED_PHONE]"),
    ("account", _SANITIZE_ACCOUNT_RE, "[REDACTED_ACCOUNT]"),
)


def est_tokens(text: str) -> int:
    """Estimate token count using ~4 chars per token over LF-normalized text."""
    norm = text.replace("\r\n", "\n")
    return 0 if not norm else max(1, (len(norm) + 3) // 4)


def _slugify(text: str, default: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or default


def parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    """Parse minimal YAML frontmatter (scalars, booleans, folded/block strings, string lists)."""
    lines = text.replace("\r\n", "\n").splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return None, text

    data: dict[str, Any] = {}
    i = 1
    while i < end_idx:
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in raw or raw.startswith(" "):
            return None, text
        key, rest = raw.split(":", 1)
        key = key.strip()
        val = rest.strip()
        if not key:
            return None, text

        if val in (">-", ">", "|", "|-"):
            i += 1
            block: list[str] = []
            while i < end_idx and (lines[i].startswith(" ") or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            data[key] = " ".join(x for x in block if x)
            continue

        if val == "":
            i += 1
            items: list[str] = []
            while i < end_idx and (lines[i].startswith(" ") or not lines[i].strip()):
                sub = lines[i].strip()
                if not sub or sub.startswith("#"):
                    i += 1
                    continue
                if not sub.startswith("- "):
                    return None, text
                items.append(sub[2:].strip().strip("'\""))
                i += 1
            data[key] = items
            continue

        low = val.lower()
        if low == "true":
            data[key] = True
        elif low == "false":
            data[key] = False
        else:
            data[key] = val.strip("'\"")
        i += 1

    return data, "\n".join(lines[end_idx + 1 :])


def _check_forbidden(rel: str, text: str) -> list[str]:
    if rel in FORBIDDEN_ALLOWLIST:
        return []
    low = text.lower()
    return [f"{rel}: contains forbidden dependency '{w}'" for w in FORBIDDEN_DEPS if w in low]


def _validate_agent(p: Path, root: Path) -> list[str]:
    rel = p.relative_to(root).as_posix()
    txt = p.read_text(encoding="utf-8")
    errors = _check_forbidden(rel, txt)
    tok = est_tokens(txt)
    if tok > TOKEN_CAPS["agent"]:
        errors.append(f"{rel}: exceeds token cap ({tok} > {TOKEN_CAPS['agent']})")

    fm, _ = parse_frontmatter(txt)
    if not fm:
        return errors + [f"{rel}: missing or invalid YAML frontmatter"]

    if fm.get("name") != p.stem:
        errors.append(f"{rel}: frontmatter name must equal '{p.stem}'")
    if not isinstance(fm.get("description"), str) or not str(fm["description"]).strip():
        errors.append(f"{rel}: missing description")
    if fm.get("model") not in ALLOWED_MODELS:
        errors.append(f"{rel}: invalid model '{fm.get('model')}'")
    if fm.get("commandExecutionPolicy") != "sandbox":
        errors.append(f"{rel}: commandExecutionPolicy must be 'sandbox'")
    if not isinstance(fm.get("mainAgent"), bool) or not isinstance(fm.get("subagent"), bool):
        errors.append(f"{rel}: mainAgent and subagent must be booleans")
    elif not fm["mainAgent"] and not fm["subagent"]:
        errors.append(f"{rel}: at least one of mainAgent or subagent must be true")

    tools = fm.get("tools")
    if not isinstance(tools, list) or not tools:
        errors.append(f"{rel}: tools must be a non-empty list")
    else:
        bad = [t for t in tools if t not in ALLOWED_TOOLS]
        if bad:
            errors.append(f"{rel}: invalid tool(s) {bad}")
        if p.stem == "muse":
            write_tools = [t for t in tools if t not in READ_ONLY_TOOLS]
            if write_tools:
                errors.append(f"{rel}: muse must stay read-only, found {write_tools}")
    return errors


def _validate_skill(p: Path, root: Path) -> list[str]:
    rel = p.relative_to(root).as_posix()
    txt = p.read_text(encoding="utf-8")
    errors = _check_forbidden(rel, txt)
    tok = est_tokens(txt)
    if tok > TOKEN_CAPS["skill"]:
        errors.append(f"{rel}: exceeds token cap ({tok} > {TOKEN_CAPS['skill']})")

    fm, _ = parse_frontmatter(txt)
    if not fm:
        return errors + [f"{rel}: missing or invalid YAML frontmatter"]
    if fm.get("name") != p.parent.name:
        errors.append(f"{rel}: frontmatter name must equal '{p.parent.name}'")
    if not isinstance(fm.get("description"), str) or not str(fm["description"]).strip():
        errors.append(f"{rel}: missing description")
    tools = fm.get("tools")
    if tools is not None:
        if not isinstance(tools, list) or any(t not in ALLOWED_TOOLS for t in tools):
            errors.append(f"{rel}: invalid tools list")
    return errors


def validate_repo(root: Path = ROOT) -> list[str]:
    """Validate AGENTS.md, .agents roles/skills, token caps, and native-only rules."""
    errors: list[str] = []
    agents_md = root / "AGENTS.md"
    if not agents_md.is_file():
        errors.append("Missing AGENTS.md")
    else:
        tok = est_tokens(agents_md.read_text(encoding="utf-8"))
        if tok > TOKEN_CAPS["AGENTS.md"]:
            errors.append(f"AGENTS.md exceeds token cap ({tok} > {TOKEN_CAPS['AGENTS.md']})")

    agents_dir = root / ".agents" / "agents"
    for req in REQUIRED_AGENTS:
        if not (agents_dir / req).is_file():
            errors.append(f"Missing required agent .agents/agents/{req}")
    if agents_dir.is_dir():
        for p in sorted(agents_dir.glob("*.md")):
            errors.extend(_validate_agent(p, root))

    skills_dir = root / ".agents" / "skills"
    for req in REQUIRED_SKILLS:
        if not (skills_dir / req / "SKILL.md").is_file():
            errors.append(f"Missing required skill .agents/skills/{req}/SKILL.md")
    if skills_dir.is_dir():
        for p in sorted(skills_dir.glob("*/SKILL.md")):
            errors.extend(_validate_skill(p, root))

    scan_dirs = [root / ".agents", root / ".kepler", root / "skills", root / "scripts"]
    seen: set[Path] = set()
    for base in scan_dirs:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p in seen or "__pycache__" in p.parts or p.suffix == ".pyc":
                continue
            seen.add(p)
            rel = p.relative_to(root).as_posix()
            if rel.startswith(".agents/agents/") or (rel.startswith(".agents/skills/") and p.name == "SKILL.md"):
                continue
            errors.extend(_check_forbidden(rel, p.read_text(encoding="utf-8", errors="ignore")))

    return errors


def cmd_validate(_: argparse.Namespace) -> int:
    errors = validate_repo(ROOT)
    print(json.dumps({"status": "PASS" if not errors else "FAIL", "errors": errors}, indent=2))
    return 0 if not errors else 1


def _should_skip(rel_parts: tuple[str, ...], name: str) -> bool:
    return any(part in {".git", ".shadow", "__pycache__"} for part in rel_parts) or name.endswith(".pyc")


def cmd_budget(_: argparse.Namespace) -> int:
    rows: list[dict[str, Any]] = []
    total_tok = 0
    prompt_tok = 0
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel_path = p.relative_to(ROOT)
        if _should_skip(rel_path.parts, p.name):
            continue
        rel = rel_path.as_posix()
        tok = est_tokens(p.read_text(encoding="utf-8", errors="ignore"))
        total_tok += tok
        if rel == "AGENTS.md" or rel.startswith(".agents/"):
            prompt_tok += tok
        rows.append({"file": rel, "est_tokens": tok})
    print(json.dumps({
        "prompt_layer_tokens": prompt_tok,
        "total_tokens": total_tok,
        "caps": TOKEN_CAPS,
        "files": rows,
    }, indent=2))
    return 0


def _format_func_sig(node: ast.FunctionDef | ast.AsyncFunctionDef, indent: str = "") -> str:
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    args_src = ast.unparse(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    doc = ast.get_docstring(node)
    doc_suffix = f"  # {doc.splitlines()[0].strip()}" if doc else ""
    return f"{indent}L{node.lineno}: {prefix}{node.name}({args_src}){ret}:{doc_suffix}"


def extract_skeleton(source: str, max_lines: int = 80) -> list[str]:
    """Extract Python class/function signatures and 1-line docstrings with line numbers."""
    tree = ast.parse(source)
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            base_str = f"({bases})" if bases else ""
            doc = ast.get_docstring(node)
            doc_suffix = f"  # {doc.splitlines()[0].strip()}" if doc else ""
            out.append(f"L{node.lineno}: class {node.name}{base_str}:{doc_suffix}")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(_format_func_sig(child, indent="  "))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(_format_func_sig(node))
    return out[: max(0, max_lines)]


def cmd_context_pack(args: argparse.Namespace) -> int:
    out: list[str] = []
    limit = max(0, args.max_lines)
    for raw in args.paths:
        p = Path(raw)
        if not p.is_file():
            continue
        source = p.read_text(encoding="utf-8", errors="ignore")
        lines = source.splitlines()
        if args.skeleton and p.suffix == ".py":
            try:
                kept = extract_skeleton(source, limit)
            except SyntaxError:
                kept = [ln.rstrip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")][:limit]
        else:
            kept = [ln.rstrip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")][:limit]
        out.append(f"=== {p.as_posix()} ({len(kept)}/{len(lines)} lines) ===")
        out.extend(kept)
    text = "\n".join(out)
    print(text)
    print(f"\n[est_tokens={est_tokens(text)}]", file=sys.stderr)
    return 0


def cmd_diff_pack(args: argparse.Namespace) -> int:
    ctx = max(0, args.context)
    max_tok = max(1, args.max_tokens)
    res = subprocess.run(
        ["git", "diff", "HEAD", f"-U{ctx}", "--no-color"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    if res.returncode != 0:
        res = subprocess.run(
            ["git", "diff", f"-U{ctx}", "--no-color"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
    diff_text = res.stdout.strip()
    if not diff_text:
        print("(no diff)")
        print("\n[est_tokens=2]", file=sys.stderr)
        return 0

    kept: list[str] = []
    max_chars = max_tok * 4
    used = 0
    for ln in diff_text.splitlines():
        add_len = len(ln) + (1 if kept else 0)
        if used + add_len > max_chars:
            break
        kept.append(ln)
        used += add_len
    packed = "\n".join(kept) if kept else diff_text[:max_chars]
    print(packed)
    print(f"\n[est_tokens={est_tokens(packed)}]", file=sys.stderr)
    return 0


def get_db_path() -> Path:
    env_path = os.environ.get("SHADOW_DB_PATH")
    return Path(env_path) if env_path else DB_PATH


def get_sprints_dir(db_path: Path | None = None) -> Path:
    """Return local sprints directory colocated under the SQLite database parent."""
    return (db_path or get_db_path()).parent / "sprints"


def get_adr_dir() -> Path:
    """Return ADR directory, respecting SHADOW_ADR_DIR override."""
    env_dir = os.environ.get("SHADOW_ADR_DIR", "").strip()
    return Path(env_dir) if env_dir else DEFAULT_ADR_DIR


def open_db(db_path: Path | None = None) -> sqlite3.Connection:
    """Open SQLite WAL connection and migrate items, memos (FTS5), runs, and repos tables cleanly."""
    target = db_path or get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS items ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL, "
        "notes TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL)"
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(items)").fetchall()}
    if "notes" not in cols:
        conn.execute("ALTER TABLE items ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS memos USING fts5(topic, body, updated_at UNINDEXED)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS runs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, task TEXT NOT NULL, "
        "tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS repos ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, "
        "linked_at TEXT NOT NULL)"
    )
    conn.commit()
    return conn


def compute_metrics(conn: sqlite3.Connection) -> dict[str, Any]:
    """Aggregate run counts, token usage by role, open item counts, and memo count."""
    by_role: dict[str, dict[str, int]] = {
        role: {"runs": 0, "tokens_in": 0, "tokens_out": 0, "total_tokens": 0}
        for role in VALID_ROLES
    }
    for role, cnt, tin, tout in conn.execute(
        "SELECT role, COUNT(*), COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_out), 0) "
        "FROM runs GROUP BY role"
    ).fetchall():
        by_role[role] = {
            "runs": int(cnt),
            "tokens_in": int(tin),
            "tokens_out": int(tout),
            "total_tokens": int(tin) + int(tout),
        }

    total_runs = sum(v["runs"] for v in by_role.values())
    total_tokens_in = sum(v["tokens_in"] for v in by_role.values())
    total_tokens_out = sum(v["tokens_out"] for v in by_role.values())
    total_tokens = total_tokens_in + total_tokens_out

    open_counts = {k: 0 for k in VALID_KINDS}
    for kind, cnt in conn.execute(
        "SELECT kind, COUNT(*) FROM items WHERE status='open' GROUP BY kind"
    ).fetchall():
        open_counts[kind] = int(cnt)
    done_items = int(conn.execute("SELECT COUNT(*) FROM items WHERE status='done'").fetchone()[0])
    memo_count = int(conn.execute("SELECT COUNT(*) FROM memos").fetchone()[0])

    return {
        "total_runs": total_runs,
        "total_tokens": total_tokens,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "by_role": by_role,
        "open_dev": open_counts["dev"],
        "open_creative": open_counts["creative"],
        "open_decision": open_counts["decision"],
        "done_items": done_items,
        "memo_count": memo_count,
    }


def _is_git_repo(path: Path) -> bool:
    if not path.is_dir():
        return False
    if (path / ".git").exists():
        return True
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and proc.stdout.strip().lower() == "true"


def list_repos(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List linked repos from SQLite with live filesystem and git checks."""
    rows = conn.execute(
        "SELECT id, name, path, linked_at FROM repos ORDER BY id DESC"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for repo_id, name, raw_path, linked_at in rows:
        p = Path(raw_path)
        exists = p.is_dir()
        out.append({
            "id": int(repo_id),
            "name": name,
            "path": raw_path,
            "linked_at": linked_at,
            "exists": exists,
            "is_git": _is_git_repo(p) if exists else False,
        })
    return out


def _fts_quote_query(query: str) -> str:
    tokens = [tok for tok in re.split(r"\s+", query.strip()) if tok]
    return " ".join('"' + tok.replace('"', '""') + '"' for tok in tokens)


def upsert_memo(conn: sqlite3.Connection, topic: str, body: str, now: str | None = None) -> dict[str, str]:
    """Insert or replace a memo by topic in the FTS5 memos table."""
    ts = now or datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM memos WHERE topic = ?", (topic,))
    conn.execute("INSERT INTO memos(topic, body, updated_at) VALUES (?, ?, ?)", (topic, body, ts))
    conn.commit()
    return {"topic": topic, "body": body, "updated_at": ts}


def search_memos(conn: sqlite3.Connection, query: str = "", limit: int = 25) -> list[dict[str, str]]:
    """Query FTS5 memos by BM25 match when query is given, or list recent memos."""
    lim = max(1, limit)
    q = query.strip()
    if not q:
        rows = conn.execute(
            "SELECT topic, body, updated_at FROM memos ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (lim,),
        ).fetchall()
    else:
        sql = "SELECT topic, body, updated_at FROM memos WHERE memos MATCH ? ORDER BY bm25(memos) LIMIT ?"
        try:
            rows = conn.execute(sql, (q, lim)).fetchall()
        except sqlite3.OperationalError:
            quoted = _fts_quote_query(q)
            rows = conn.execute(sql, (quoted, lim)).fetchall() if quoted else []
    return [{"topic": r[0], "body": r[1], "updated_at": r[2]} for r in rows]


def _parse_sprint_md(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="ignore").replace("\r\n", "\n")
    lines = raw.splitlines()
    title = path.stem
    audience = ""
    constraint = ""
    sections: dict[str, str] = {}
    current_sec: str | None = None
    buf: list[str] = []

    for ln in lines:
        if ln.startswith("# ") and title == path.stem and current_sec is None:
            heading = ln[2:].strip()
            title = heading[7:].strip() if heading.lower().startswith("sprint:") else heading
            continue
        if ln.startswith("## "):
            if current_sec is not None:
                sections[current_sec] = "\n".join(buf).strip()
            current_sec = ln[3:].strip()
            buf = []
            continue
        if current_sec is None:
            low = ln.lower().strip()
            if low.startswith("- audience:"):
                audience = ln.split(":", 1)[1].strip()
            elif low.startswith("- constraint:"):
                constraint = ln.split(":", 1)[1].strip()
        else:
            buf.append(ln)
    if current_sec is not None:
        sections[current_sec] = "\n".join(buf).strip()

    return {
        "slug": path.stem,
        "title": title,
        "audience": audience,
        "constraint": constraint,
        "sections": sections,
        "path": str(path),
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
    }


def _extract_spec_fields(spec_text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for ln in spec_text.splitlines():
        clean = ln.strip().lstrip("-* ").strip()
        for key, label in (("goal", "goal:"), ("files", "files:"), ("constraints", "constraints:"), ("done_when", "done-when:")):
            if clean.lower().startswith(label):
                fields[key] = clean.split(":", 1)[1].strip()
                break
    return fields


def format_sprint_prompt(parsed: dict[str, Any], max_words: int = 150) -> str:
    """Render a <=150-word Goal | Files | Constraints | Done-When builder handoff prompt."""
    sections = parsed.get("sections", {})
    tension = " ".join(sections.get("Tension", "").split())
    pick = " ".join(sections.get("Chosen Pick", "").split())
    spec = sections.get("1-Hour Prototype Spec", "")
    spec_fields = _extract_spec_fields(spec)

    spec_goal = spec_fields.get("goal", "")
    if spec_goal and pick and pick not in spec_goal:
        goal = " ".join(f"{pick} {spec_goal}".split())
    else:
        goal = spec_goal or " ".join(f"{parsed['title']}: {pick or tension}".split())
    files = spec_fields.get("files") or "scripts/swarm_ctl.py, scripts/shadow_hub.py, tests/test_swarm_v2.py"
    constraints = spec_fields.get("constraints") or " ".join(
        f"{parsed.get('constraint') or 'Python 3 stdlib + SQLite WAL'}; 127.0.0.1 only".split()
    )
    done_when = spec_fields.get("done_when") or "Unit tests and validate PASS"

    parts: dict[str, list[str]] = {
        "Goal": goal.split() or [parsed["title"]],
        "Files": files.split() or ["TBD"],
        "Constraints": constraints.split() or ["native-only"],
        "Done-When": done_when.split() or ["tests", "PASS"],
    }

    def render() -> str:
        return " | ".join(f"{k}: {' '.join(v)}" for k, v in parts.items())

    while len(render().split()) > max_words:
        longest_key = max(parts, key=lambda k: len(parts[k]))
        if len(parts[longest_key]) <= 3:
            break
        parts[longest_key].pop()

    prompt = render()
    words = prompt.split()
    return " ".join(words[:max_words]) if len(words) > max_words else prompt


def list_sprints(db_path: Path | None = None) -> list[dict[str, Any]]:
    """List creative sprints under db_path.parent/'sprints' with generated builder prompts."""
    sprints_dir = get_sprints_dir(db_path)
    if not sprints_dir.is_dir():
        return []
    files = sorted(sprints_dir.glob("*.md"), key=lambda p: (-p.stat().st_mtime, p.name))
    out: list[dict[str, Any]] = []
    for p in files:
        parsed = _parse_sprint_md(p)
        sections = parsed["sections"]
        out.append({
            "slug": parsed["slug"],
            "title": parsed["title"],
            "audience": parsed["audience"],
            "constraint": parsed["constraint"],
            "tension": sections.get("Tension", ""),
            "pick": sections.get("Chosen Pick", ""),
            "path": parsed["path"],
            "updated_at": parsed["updated_at"],
            "prompt": format_sprint_prompt(parsed, max_words=150),
        })
    return out


def _cap_summary(text: str, max_tokens: int = 39) -> str:
    collapsed = " ".join(text.split())
    words = collapsed.split()
    if len(words) > max_tokens:
        words = words[:max_tokens]
    capped = " ".join(words)
    max_chars = max_tokens * 4
    while len(capped) > max_chars and len(words) > 1:
        words.pop()
        capped = " ".join(words)
    return capped[:max_chars].rstrip()


def cmd_state(args: argparse.Namespace) -> int:
    db_path = get_db_path()
    with contextlib.closing(open_db(db_path)) as conn:
        if args.action == "init":
            print(json.dumps({"status": "READY", "db": str(db_path)}))
        elif args.action == "add":
            if not args.title or not args.title.strip():
                raise SystemExit("title required for add")
            now = datetime.now(timezone.utc).isoformat()
            cur = conn.execute(
                "INSERT INTO items(kind, title, notes, status, created_at) VALUES (?, ?, ?, 'open', ?)",
                (args.kind, args.title.strip(), args.notes, now),
            )
            conn.commit()
            print(json.dumps({
                "id": cur.lastrowid,
                "kind": args.kind,
                "title": args.title.strip(),
                "notes": args.notes,
                "status": "open",
                "created_at": now,
            }))
        elif args.action == "done":
            if args.item_id is None:
                raise SystemExit("--id required for done")
            cur = conn.execute("UPDATE items SET status='done' WHERE id=?", (args.item_id,))
            conn.commit()
            if cur.rowcount == 0:
                raise SystemExit(f"Item id={args.item_id} not found")
            print(json.dumps({"id": args.item_id, "status": "done"}))
        elif args.action == "list":
            rows = conn.execute(
                "SELECT id, kind, title, notes, status, created_at FROM items ORDER BY id DESC LIMIT 25"
            ).fetchall()
            print(json.dumps([
                {"id": r[0], "kind": r[1], "title": r[2], "notes": r[3], "status": r[4], "created_at": r[5]}
                for r in rows
            ], indent=2))
    return 0


def cmd_memo(args: argparse.Namespace) -> int:
    """Manage FTS5 memos: set, search, or list."""
    with contextlib.closing(open_db(get_db_path())) as conn:
        if args.memo_action == "set":
            topic = args.topic.strip()
            if not topic:
                raise SystemExit("topic required for memo set")
            print(json.dumps(upsert_memo(conn, topic, args.body)))
        elif args.memo_action == "search":
            query = args.query.strip()
            if not query:
                raise SystemExit("query required for memo search")
            print(json.dumps(search_memos(conn, query, limit=args.limit), indent=2))
        elif args.memo_action == "list":
            print(json.dumps(search_memos(conn, "", limit=args.limit), indent=2))
    return 0


def cmd_sprint(args: argparse.Namespace) -> int:
    """Create, export, or list 4-section creative sprints under db_path.parent/'sprints'."""
    db_path = get_db_path()
    if args.sprint_action == "new":
        title = args.title.strip()
        if not title:
            raise SystemExit("title required for sprint new")
        audience = args.audience.strip() or "local developers"
        constraint = args.constraint.strip() or "Python 3 stdlib + SQLite WAL, 127.0.0.1 only"
        slug = _slugify(title, default="sprint")
        sprints_dir = get_sprints_dir(db_path)
        sprints_dir.mkdir(parents=True, exist_ok=True)
        sprint_path = sprints_dir / f"{slug}.md"
        if sprint_path.exists():
            raise SystemExit(f"Sprint already exists: {sprint_path}")

        now = datetime.now(timezone.utc).isoformat()
        md = (
            f"# Sprint: {title}\n\n"
            f"- Audience: {audience}\n"
            f"- Constraint: {constraint}\n"
            f"- Created: {now}\n\n"
            "## Tension\n"
            f"{audience} need {title} while respecting {constraint}.\n\n"
            "## 3 Angles: Safe / Sharp / Wild\n"
            f"- Safe: Minimal incremental CLI/UI step for {audience}.\n"
            f"- Sharp: Focused native workflow honoring {constraint}.\n"
            f"- Wild: Zero-ceremony single-pass flow reimagining {title}.\n\n"
            "## Chosen Pick\n"
            f"Sharp - Deliver a focused native increment for {title} within {constraint}.\n\n"
            "## 1-Hour Prototype Spec\n"
            f"- Goal: Ship local prototype for {title}.\n"
            "- Files: scripts/swarm_ctl.py, scripts/shadow_hub.py, tests/test_swarm_v2.py\n"
            f"- Constraints: {constraint}\n"
            "- Done-When: Unit tests and validate PASS.\n"
        )
        sprint_path.write_text(md, encoding="utf-8")

        notes = f"sprint:{slug} | audience:{audience} | constraint:{constraint}"
        with contextlib.closing(open_db(db_path)) as conn:
            cur = conn.execute(
                "INSERT INTO items(kind, title, notes, status, created_at) VALUES ('creative', ?, ?, 'open', ?)",
                (title, notes, now),
            )
            conn.commit()
            item_id = cur.lastrowid

        print(json.dumps({
            "slug": slug,
            "title": title,
            "audience": audience,
            "constraint": constraint,
            "path": str(sprint_path),
            "item_id": item_id,
            "created_at": now,
        }, indent=2))
    elif args.sprint_action == "export":
        slug = args.slug.strip()
        if slug.endswith(".md"):
            slug = slug[:-3]
        if not slug or Path(slug).name != slug:
            raise SystemExit("valid slug required for sprint export")
        sprint_path = get_sprints_dir(db_path) / f"{slug}.md"
        if not sprint_path.is_file():
            raise SystemExit(f"Sprint not found: {slug}")
        parsed = _parse_sprint_md(sprint_path)
        prompt = format_sprint_prompt(parsed, max_words=150)
        if args.to_prompt:
            print(prompt)
        else:
            print(json.dumps({
                "slug": slug,
                "title": parsed["title"],
                "path": str(sprint_path),
                "prompt": prompt,
            }, indent=2))
    elif args.sprint_action == "list":
        print(json.dumps(list_sprints(db_path), indent=2))
    return 0


def cmd_adr(args: argparse.Namespace) -> int:
    """Write auto-numbered ADR markdown files and index <40-token summaries in FTS5 memos."""
    adr_dir = get_adr_dir()
    if args.adr_action == "add":
        title = args.title.strip()
        decision = args.decision.strip()
        tradeoff = args.tradeoff.strip()
        if not title or not decision or not tradeoff:
            raise SystemExit("title, --decision, and --tradeoff must be non-empty")

        adr_dir.mkdir(parents=True, exist_ok=True)
        max_num = 0
        for p in adr_dir.glob("*.md"):
            m = ADR_FILE_RE.match(p.name)
            if m:
                max_num = max(max_num, int(m.group(1)))
        next_num = max_num + 1
        adr_id = f"{next_num:03d}"
        slug = _slugify(title, default="adr")
        adr_path = adr_dir / f"{adr_id}-{slug}.md"

        now = datetime.now(timezone.utc).isoformat()
        date_str = now.split("T", 1)[0]
        adr_md = (
            f"# ADR-{adr_id}: {title}\n\n"
            "- Status: Accepted\n"
            f"- Date: {date_str}\n\n"
            "## Decision\n"
            f"{decision}\n\n"
            "## Tradeoff\n"
            f"{tradeoff}\n"
        )
        adr_path.write_text(adr_md, encoding="utf-8")

        summary = _cap_summary(f"ADR-{adr_id} {title}: {decision} | Tradeoff: {tradeoff}", max_tokens=39)
        topic = f"adr-{adr_id}-{slug}"
        with contextlib.closing(open_db(get_db_path())) as conn:
            upsert_memo(conn, topic, summary, now=now)

        print(json.dumps({
            "number": next_num,
            "id": adr_id,
            "slug": slug,
            "title": title,
            "path": str(adr_path),
            "memo_topic": topic,
            "memo_summary": summary,
            "memo_tokens": est_tokens(summary),
            "created_at": now,
        }, indent=2))
    elif args.adr_action == "list":
        entries: list[dict[str, Any]] = []
        if adr_dir.is_dir():
            matched = []
            for p in adr_dir.glob("*.md"):
                m = ADR_FILE_RE.match(p.name)
                if m:
                    matched.append((int(m.group(1)), m.group(1), p))
            for num, adr_id, p in sorted(matched, key=lambda item: item[0]):
                first_line = p.read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
                title = first_line[0].lstrip("# ").strip() if first_line else p.stem
                entries.append({"number": num, "id": adr_id, "slug": p.stem, "title": title, "path": str(p)})
        print(json.dumps(entries, indent=2))
    return 0


def cmd_log_run(args: argparse.Namespace) -> int:
    """Record an agent run and its token usage in SQLite."""
    task = args.task.strip()
    if not task:
        raise SystemExit("--task required for log-run")
    if args.tokens_in < 0 or args.tokens_out < 0:
        raise SystemExit("--in and --out must be >= 0")
    now = datetime.now(timezone.utc).isoformat()
    with contextlib.closing(open_db(get_db_path())) as conn:
        cur = conn.execute(
            "INSERT INTO runs(role, task, tokens_in, tokens_out, created_at) VALUES (?, ?, ?, ?, ?)",
            (args.role, task, args.tokens_in, args.tokens_out, now),
        )
        conn.commit()
        run_id = cur.lastrowid
    print(json.dumps({
        "id": run_id,
        "role": args.role,
        "task": task,
        "tokens_in": args.tokens_in,
        "tokens_out": args.tokens_out,
        "created_at": now,
    }))
    return 0


def cmd_stats(_: argparse.Namespace) -> int:
    """Emit aggregated run, token, open item, and memo metrics as JSON."""
    with contextlib.closing(open_db(get_db_path())) as conn:
        print(json.dumps(compute_metrics(conn), indent=2))
    return 0


def _remove_existing(dst: Path) -> None:
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)


def _copy_entry(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".shadow"))
    else:
        shutil.copy2(src, dst)


def _link_or_copy(src: Path, dst: Path, copy_mode: bool) -> str:
    _remove_existing(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if copy_mode:
        _copy_entry(src, dst)
        return "copy"
    try:
        dst.symlink_to(src, target_is_directory=src.is_dir())
        return "symlink"
    except OSError:
        _copy_entry(src, dst)
        return "copy_fallback"


def _ensure_gitignore_shadow(target: Path) -> bool:
    gitignore = target / ".gitignore"
    raw = gitignore.read_bytes().decode("utf-8", errors="ignore") if gitignore.is_file() else ""
    if any(line.strip() in {".shadow/", ".shadow"} for line in raw.splitlines()):
        return False
    prefix = "" if not raw or raw.endswith("\n") else "\n"
    gitignore.write_bytes((raw + prefix + ".shadow/\n").encode("utf-8"))
    return True


def cmd_link_repo(args: argparse.Namespace) -> int:
    """Link or copy Shadow Swarm files into a target repository and register it in SQLite."""
    target = Path(args.target_path).resolve()
    if not target.is_dir():
        print(json.dumps({"error": f"Target directory does not exist: {target}"}), file=sys.stderr)
        return 1

    entries = ("AGENTS.md", ".agents", "scripts/swarm_ctl.py")
    modes: list[str] = []
    if target != ROOT.resolve():
        for rel in entries:
            src = ROOT / rel
            if not src.exists():
                print(json.dumps({"error": f"Missing source entry: {rel}"}), file=sys.stderr)
                return 1
            modes.append(_link_or_copy(src, target / rel, copy_mode=args.copy))
    mode = "self" if not modes else (modes[0] if len(set(modes)) == 1 else "mixed")
    gitignore_updated = _ensure_gitignore_shadow(target)

    now = datetime.now(timezone.utc).isoformat()
    with contextlib.closing(open_db(get_db_path())) as conn:
        conn.execute(
            "INSERT INTO repos(name, path, linked_at) VALUES (?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET name=excluded.name, linked_at=excluded.linked_at",
            (target.name, str(target), now),
        )
        conn.commit()
        repo_id = int(conn.execute("SELECT id FROM repos WHERE path=?", (str(target),)).fetchone()[0])

    print(json.dumps({
        "id": repo_id,
        "name": target.name,
        "path": str(target),
        "mode": mode,
        "linked": list(entries),
        "gitignore_updated": gitignore_updated,
        "linked_at": now,
    }, indent=2))
    return 0


def cmd_repos(_: argparse.Namespace) -> int:
    """List registered repositories with exists and is_git health flags."""
    with contextlib.closing(open_db(get_db_path())) as conn:
        print(json.dumps(list_repos(conn), indent=2))
    return 0


def check_staged_repo(repo: Path, allow_todo: bool = False) -> tuple[int, dict[str, Any]]:
    """Inspect staged git changes in a single diff pass for secrets, forbidden deps, and marker comments."""
    t0 = time.perf_counter()
    proc = subprocess.run(
        [
            "git",
            "-c",
            "core.quotePath=false",
            "-C",
            str(repo),
            "diff",
            "--cached",
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            "--diff-filter=ACM",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        check=False,
    )
    if proc.returncode != 0:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return 1, {
            "status": "FAIL",
            "repo": str(repo),
            "staged_files": 0,
            "elapsed_ms": elapsed_ms,
            "error": proc.stderr.strip() or "git diff --cached failed",
            "violations": [],
        }

    violations: list[dict[str, Any]] = []
    staged_files: set[str] = set()
    current_file: str | None = None
    line_no = 0

    for raw_line in proc.stdout.splitlines():
        if raw_line.startswith("diff --git "):
            current_file = None
            continue
        if raw_line.startswith("+++ "):
            part = raw_line[4:]
            current_file = part[2:] if part.startswith("b/") else None
            if current_file:
                staged_files.add(current_file)
            continue
        if raw_line.startswith("@@ "):
            m = HUNK_NEW_RE.search(raw_line)
            if m:
                line_no = int(m.group(1))
            continue
        if current_file is None or not raw_line.startswith("+") or raw_line.startswith("+++"):
            continue

        line = raw_line[1:]
        for kind, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                violations.append({"file": current_file, "line": line_no, "kind": kind})

        if current_file not in FORBIDDEN_ALLOWLIST:
            low = line.lower()
            for dep in FORBIDDEN_DEPS:
                if dep in low:
                    violations.append({"file": current_file, "line": line_no, "kind": f"forbidden-dep:{dep}"})

        if not allow_todo and Path(current_file).suffix.lower() in CODE_EXTS and DEFERRED_MARKER_RE.search(line):
            violations.append({"file": current_file, "line": line_no, "kind": "deferred-marker"})

        line_no += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return (0 if not violations else 1), {
        "status": "PASS" if not violations else "FAIL",
        "repo": str(repo),
        "staged_files": len(staged_files),
        "elapsed_ms": elapsed_ms,
        "violations": violations,
    }


def cmd_check_staged(args: argparse.Namespace) -> int:
    """Scan staged git lines for secrets, forbidden deps, and JS/TS/Py deferred markers."""
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    rc, payload = check_staged_repo(repo, allow_todo=args.allow_todo)
    print(json.dumps(payload, indent=2))
    return rc


def cmd_install_hooks(args: argparse.Namespace) -> int:
    """Install LF executable pre-commit hook using git rev-parse --git-path hooks."""
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-path", "hooks"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        print(json.dumps({"error": proc.stderr.strip() or f"Not a git repository: {repo}"}), file=sys.stderr)
        return 1

    raw_hooks = Path(proc.stdout.strip())
    hooks_dir = raw_hooks if raw_hooks.is_absolute() else (repo / raw_hooks)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    fallback_ctl = Path(__file__).resolve().as_posix()
    script = (
        "#!/usr/bin/env sh\n"
        "set -eu\n"
        "REPO_ROOT=\"$(git rev-parse --show-toplevel)\"\n"
        "CTL=\"$REPO_ROOT/scripts/swarm_ctl.py\"\n"
        "if [ ! -e \"$CTL\" ]; then\n"
        f"  CTL=\"{fallback_ctl}\"\n"
        "fi\n"
        "if command -v python3 >/dev/null 2>&1; then\n"
        "  PY=python3\n"
        "else\n"
        "  PY=python\n"
        "fi\n"
        "\"$PY\" \"$CTL\" check-staged --repo \"$REPO_ROOT\"\n"
        "exec \"$PY\" \"$CTL\" validate\n"
    )
    hook_path.write_bytes(script.encode("utf-8"))
    os.chmod(hook_path, 0o755)
    print(json.dumps({"status": "INSTALLED", "repo": str(repo), "hook": str(hook_path)}, indent=2))
    return 0


def _check_fts5() -> bool:
    try:
        with contextlib.closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE VIRTUAL TABLE _fts_probe USING fts5(x)")
        return True
    except sqlite3.Error:
        return False


def _git_doctor_info(root: Path) -> dict[str, Any]:
    git_bin = shutil.which("git")
    if not git_bin:
        return {"available": False, "version": None, "is_repo": False, "branch": None, "is_worktree": False, "worktrees": 0}
    ver_proc = subprocess.run([git_bin, "--version"], capture_output=True, text=True, check=False, timeout=2)
    version = ver_proc.stdout.strip() if ver_proc.returncode == 0 else None
    repo_proc = subprocess.run(
        [git_bin, "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
        timeout=2,
    )
    is_repo = repo_proc.returncode == 0 and repo_proc.stdout.strip().lower() == "true"
    branch: str | None = None
    worktrees = 0
    if is_repo:
        br_proc = subprocess.run(
            [git_bin, "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        if br_proc.returncode == 0:
            branch = br_proc.stdout.strip() or None
        wt_proc = subprocess.run(
            [git_bin, "-C", str(root), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        if wt_proc.returncode == 0:
            worktrees = sum(1 for ln in wt_proc.stdout.splitlines() if ln.startswith("worktree "))
    is_worktree = (root / ".git").is_file() or worktrees > 1
    return {
        "available": True,
        "version": version,
        "is_repo": is_repo,
        "branch": branch,
        "is_worktree": is_worktree,
        "worktrees": worktrees,
    }


def cmd_doctor(_: argparse.Namespace) -> int:
    """Emit environment diagnostics, validate status, and linked repos as JSON."""
    py_ok = sys.version_info >= (3, 10)
    fts5_ok = _check_fts5()
    git_info = _git_doctor_info(ROOT)
    agy_path = shutil.which("agy")
    val_errors = validate_repo(ROOT)
    with contextlib.closing(open_db(get_db_path())) as conn:
        linked_repos = list_repos(conn)

    ok = py_ok and fts5_ok and not val_errors
    print(json.dumps({
        "status": "PASS" if ok else "FAIL",
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "ok": py_ok,
        },
        "fts5": {
            "ok": fts5_ok,
            "sqlite_version": sqlite3.sqlite_version,
        },
        "git": git_info,
        "agy": {
            "available": bool(agy_path),
            "path": agy_path,
        },
        "validate": {
            "status": "PASS" if not val_errors else "FAIL",
            "errors": val_errors,
        },
        "linked_repos_count": len(linked_repos),
        "linked_repos": linked_repos,
    }, indent=2))
    return 0 if ok else 1


def sanitize_text(text: str) -> dict[str, Any]:
    """Redact secrets, emails, wealth terms, amounts, phones, and account/SSN digits."""
    current = text
    categories: list[str] = []
    total = 0
    for category, pattern, replacement in SANITIZE_RULES:
        current, count = pattern.subn(replacement, current)
        if count:
            categories.append(category)
            total += count
    return {
        "sanitized_text": current,
        "redaction_count": total,
        "categories": categories,
    }


def cmd_sanitize(args: argparse.Namespace) -> int:
    """Redact sensitive tokens from a file path or stdin (`-`)."""
    if args.path == "-":
        raw = sys.stdin.read()
    else:
        target = Path(args.path)
        if not target.is_file():
            print(json.dumps({"error": f"File not found: {args.path}"}), file=sys.stderr)
            return 1
        raw = target.read_text(encoding="utf-8", errors="replace")
    result = sanitize_text(raw)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        sys.stdout.write(result["sanitized_text"])
    return 0


def _git_output(repo: Path, args: list[str]) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotePath=false", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    return [ln.rstrip() for ln in proc.stdout.splitlines() if ln.strip()]


def _trim_words(text: str, limit: int) -> str:
    words = text.split()
    if len(words) <= limit:
        return " ".join(words)
    return " ".join(words[:limit]) + "..."


def _compact_diff_stat(lines: list[str]) -> list[str]:
    cleaned = [" ".join(ln.split()) for ln in lines if ln.strip()]
    if len(cleaned) <= 4:
        return cleaned
    return [*cleaned[:3], cleaned[-1]]


def build_handoff(
    repo: Path | None = None,
    db_path: Path | None = None,
    max_words: int = 250,
) -> dict[str, Any]:
    """Build a <=max_words Kepler handoff summary of git state, open items, and latest memos."""
    target_repo = (repo or ROOT).resolve()
    limit = max(1, int(max_words))
    git_info = _git_doctor_info(target_repo)
    is_repo = bool(git_info.get("is_repo"))
    branch = git_info.get("branch") or ("HEAD" if is_repo else "no-git")
    wt_kind = "worktree" if git_info.get("is_worktree") else ("repo" if is_repo else "dir")
    header = f"Branch: {branch} | Worktree: {target_repo.name} ({wt_kind})"

    status_lines = [ln.strip() for ln in _git_output(target_repo, ["status", "--short"])[:10]] if is_repo else []
    staged_lines = _compact_diff_stat(_git_output(target_repo, ["diff", "--cached", "--stat", "--no-color"])) if is_repo else []
    unstaged_lines = _compact_diff_stat(_git_output(target_repo, ["diff", "--stat", "--no-color"])) if is_repo else []

    with contextlib.closing(open_db(db_path or get_db_path())) as conn:
        item_rows = conn.execute(
            "SELECT id, kind, title FROM items WHERE status='open' ORDER BY id DESC LIMIT 3"
        ).fetchall()
        memo_rows = search_memos(conn, "", limit=3)

    open_items = [f"#{r[0]} [{r[1]}] {_trim_words(str(r[2]), 12)}" for r in item_rows]
    memos = [f"{m['topic']}: {_trim_words(m['body'], 14)}" for m in memo_rows]

    buckets: list[tuple[str, list[str], str]] = [
        ("Status", status_lines, "clean"),
        ("Open items", open_items, "none"),
        ("Memos", memos, "none"),
        ("Staged diff --stat", staged_lines, "none"),
        ("Unstaged diff --stat", unstaged_lines, "none"),
    ]

    def render() -> str:
        lines = [header]
        for label, entries, empty_val in buckets:
            body = "; ".join(entries) if entries else empty_val
            lines.append(f"{label}: {body}")
        return "\n".join(lines)

    while len(render().split()) > limit:
        shrinkable = [b for b in buckets if len(b[1]) > 1]
        if not shrinkable:
            break
        longest = max(shrinkable, key=lambda b: len(" ".join(b[1]).split()))
        longest[1].pop()

    text = render()
    words = text.split()
    if len(words) > limit:
        text = " ".join(words[:limit])
        words = text.split()
    return {"handoff": text, "word_count": len(words)}


def cmd_handoff(args: argparse.Namespace) -> int:
    """Emit <=250-word Kepler handoff summary covering git, items, memos, and diff stats."""
    repo = Path(args.repo).resolve() if args.repo else ROOT
    payload = build_handoff(repo=repo, db_path=get_db_path(), max_words=args.max_words)
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(payload["handoff"])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Shadow Swarm v2.5 Native CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="Validate roles, skills, token caps, and native rules").set_defaults(func=cmd_validate)
    sub.add_parser("budget", help="Show estimated token footprint and prompt-layer count").set_defaults(func=cmd_budget)

    p_pack = sub.add_parser("context-pack", help="Emit minimal stripped or AST-skeleton context")
    p_pack.add_argument("paths", nargs="+")
    p_pack.add_argument("--max-lines", type=int, default=80)
    p_pack.add_argument("--skeleton", action="store_true")
    p_pack.set_defaults(func=cmd_context_pack)

    p_diff = sub.add_parser("diff-pack", help="Emit token-capped git diff")
    p_diff.add_argument("--context", type=int, default=2)
    p_diff.add_argument("--max-tokens", type=int, default=800)
    p_diff.set_defaults(func=cmd_diff_pack)

    p_state = sub.add_parser("state", help="Manage native local SQLite WAL state")
    p_state.add_argument("action", choices=["init", "add", "list", "done"])
    p_state.add_argument("title", nargs="?")
    p_state.add_argument("--kind", default="dev", choices=VALID_KINDS)
    p_state.add_argument("--notes", default="")
    p_state.add_argument("--id", dest="item_id", type=int)
    p_state.set_defaults(func=cmd_state)

    p_memo = sub.add_parser("memo", help="Manage FTS5 local memos")
    memo_sub = p_memo.add_subparsers(dest="memo_action", required=True)
    p_memo_set = memo_sub.add_parser("set", help="Set or update a memo by topic")
    p_memo_set.add_argument("topic")
    p_memo_set.add_argument("body")
    p_memo_set.set_defaults(func=cmd_memo)

    p_memo_search = memo_sub.add_parser("search", help="Search memos via FTS5")
    p_memo_search.add_argument("query")
    p_memo_search.add_argument("--limit", type=int, default=5)
    p_memo_search.set_defaults(func=cmd_memo)

    p_memo_list = memo_sub.add_parser("list", help="List recent memos")
    p_memo_list.add_argument("--limit", type=int, default=25)
    p_memo_list.set_defaults(func=cmd_memo)

    p_sprint = sub.add_parser("sprint", help="Manage creative sprints and builder handoff prompts")
    sprint_sub = p_sprint.add_subparsers(dest="sprint_action", required=True)
    p_sprint_new = sprint_sub.add_parser("new", help="Create 4-section sprint markdown and log creative item")
    p_sprint_new.add_argument("title")
    p_sprint_new.add_argument("--audience", default="local developers")
    p_sprint_new.add_argument("--constraint", default="Python 3 stdlib + SQLite WAL, 127.0.0.1 only")
    p_sprint_new.set_defaults(func=cmd_sprint)

    p_sprint_export = sprint_sub.add_parser("export", help="Export sprint as <=150-word builder handoff prompt")
    p_sprint_export.add_argument("slug")
    p_sprint_export.add_argument("--to-prompt", action="store_true")
    p_sprint_export.set_defaults(func=cmd_sprint)

    p_sprint_list = sprint_sub.add_parser("list", help="List saved creative sprints")
    p_sprint_list.set_defaults(func=cmd_sprint)

    p_adr = sub.add_parser("adr", help="Manage Architecture Decision Records and FTS5 memo index")
    adr_sub = p_adr.add_subparsers(dest="adr_action", required=True)
    p_adr_add = adr_sub.add_parser("add", help="Write auto-numbered ADR and index <40-token summary in memos")
    p_adr_add.add_argument("title")
    p_adr_add.add_argument("--decision", required=True)
    p_adr_add.add_argument("--tradeoff", required=True)
    p_adr_add.set_defaults(func=cmd_adr)

    p_adr_list = adr_sub.add_parser("list", help="List saved ADR files")
    p_adr_list.set_defaults(func=cmd_adr)

    p_run = sub.add_parser("log-run", help="Log an agent run and token counts")
    p_run.add_argument("--role", required=True, choices=VALID_ROLES)
    p_run.add_argument("--in", dest="tokens_in", required=True, type=int)
    p_run.add_argument("--out", dest="tokens_out", required=True, type=int)
    p_run.add_argument("--task", required=True)
    p_run.set_defaults(func=cmd_log_run)

    sub.add_parser("stats", help="Show run, token, and item summary metrics").set_defaults(func=cmd_stats)

    p_link = sub.add_parser("link-repo", help="Link or copy Shadow Swarm files into a target repo")
    p_link.add_argument("target_path")
    p_link.add_argument("--copy", action="store_true")
    p_link.set_defaults(func=cmd_link_repo)

    sub.add_parser("repos", help="List linked repositories and verify disk/git status").set_defaults(func=cmd_repos)

    p_check = sub.add_parser("check-staged", help="Scan staged git diff for secrets, forbidden deps, and markers")
    p_check.add_argument("--allow-todo", action="store_true")
    p_check.add_argument("--repo", default=None)
    p_check.set_defaults(func=cmd_check_staged)

    p_hooks = sub.add_parser("install-hooks", help="Install LF executable pre-commit hook")
    p_hooks.add_argument("--repo", default=None)
    p_hooks.set_defaults(func=cmd_install_hooks)

    sub.add_parser("doctor", help="Emit local environment, validate, and linked-repo diagnostics").set_defaults(func=cmd_doctor)

    p_sanitize = sub.add_parser("sanitize", help="Redact secrets, PII, financial amounts, and wealth terms")
    p_sanitize.add_argument("path", help="Input file path or '-' for stdin")
    p_sanitize.add_argument("--json", action="store_true")
    p_sanitize.set_defaults(func=cmd_sanitize)

    p_handoff = sub.add_parser("handoff", help="Emit <=250-word Kepler handoff summary")
    p_handoff.add_argument("--max-words", type=int, default=250)
    p_handoff.add_argument("--repo", default=None)
    p_handoff.add_argument("--json", action="store_true")
    p_handoff.set_defaults(func=cmd_handoff)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
