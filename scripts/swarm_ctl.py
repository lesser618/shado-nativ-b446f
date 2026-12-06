#!/usr/bin/env python3
"""Shadow Swarm v2 (Kepler Native) CLI: validate, token budget, context-pack, and local SQLite state."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / ".shadow" / "state.db"
TOKEN_CAPS = {"AGENTS.md": 260, "role": 260, "skill": 180}
FORBIDDEN_DEPS = ("supabase", "cloudflare", "antigravity")


def est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _check_forbidden(rel: str, text: str) -> list[str]:
    if rel in {"AGENTS.md", "scripts/swarm_ctl.py"}:
        return []
    low = text.lower()
    return [f"{rel}: contains forbidden dependency '{w}'" for w in FORBIDDEN_DEPS if w in low]


def cmd_validate(_: argparse.Namespace) -> int:
    errors: list[str] = []
    agents_md = ROOT / "AGENTS.md"
    if not agents_md.exists():
        errors.append("Missing AGENTS.md")
    else:
        tok = est_tokens(agents_md.read_text(encoding="utf-8"))
        if tok > TOKEN_CAPS["AGENTS.md"]:
            errors.append(f"AGENTS.md exceeds token cap ({tok} > {TOKEN_CAPS['AGENTS.md']})")

    for p in sorted((ROOT / ".kepler/roles").glob("*.md")):
        txt = p.read_text(encoding="utf-8")
        tok = est_tokens(txt)
        if tok > TOKEN_CAPS["role"]:
            errors.append(f"{p.name}: exceeds token cap ({tok} > {TOKEN_CAPS['role']})")
        errors.extend(_check_forbidden(str(p.relative_to(ROOT)), txt))

    for p in sorted((ROOT / "skills").glob("*/SKILL.md")):
        txt = p.read_text(encoding="utf-8")
        if not re.search(r"^name:\s*\S+", txt, re.M) or not re.search(r"^description:\s*\S+", txt, re.M):
            errors.append(f"{p.parent.name}/SKILL.md: missing frontmatter name or description")
        tok = est_tokens(txt)
        if tok > TOKEN_CAPS["skill"]:
            errors.append(f"{p.parent.name}/SKILL.md: exceeds token cap ({tok} > {TOKEN_CAPS['skill']})")
        errors.extend(_check_forbidden(str(p.relative_to(ROOT)), txt))

    print(json.dumps({"status": "PASS" if not errors else "FAIL", "errors": errors}, indent=2))
    return 0 if not errors else 1


def cmd_budget(_: argparse.Namespace) -> int:
    rows = []
    total_tok = 0
    prompt_tok = 0
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or ".shadow" in p.parts:
            continue
        rel = str(p.relative_to(ROOT))
        tok = est_tokens(p.read_text(encoding="utf-8", errors="ignore"))
        total_tok += tok
        if rel == "AGENTS.md" or rel.startswith(".kepler/") or rel.startswith("skills/"):
            prompt_tok += tok
        rows.append({"file": rel, "est_tokens": tok})
    print(json.dumps({
        "prompt_layer_tokens": prompt_tok,
        "total_kit_tokens": total_tok,
        "v1_baseline_total_tokens": 9196,
        "savings_vs_v1_pct": round((1 - total_tok / 9196) * 100, 1),
        "files": rows,
    }, indent=2))
    return 0


def cmd_context_pack(args: argparse.Namespace) -> int:
    out: list[str] = []
    for raw in args.paths:
        p = Path(raw)
        if not p.is_file():
            continue
        lines = [ln.rstrip() for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()]
        kept = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")][: args.max_lines]
        out.append(f"=== {p} ({len(kept)}/{len(lines)} lines) ===")
        out.extend(kept)
    text = "\n".join(out)
    print(text)
    print(f"\n[est_tokens={est_tokens(text)}]", file=sys.stderr)
    return 0


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS items ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL)"
    )
    conn.commit()
    return conn


def cmd_state(args: argparse.Namespace) -> int:
    conn = _db()
    if args.action == "init":
        print(json.dumps({"status": "READY", "db": str(DB_PATH)}))
    elif args.action == "add":
        if not args.title:
            raise SystemExit("--title required for add")
        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute("INSERT INTO items(kind, title, status, created_at) VALUES (?, ?, 'open', ?)", (args.kind, args.title, now))
        conn.commit()
        print(json.dumps({"id": cur.lastrowid, "kind": args.kind, "title": args.title, "status": "open"}))
    elif args.action == "done":
        if args.item_id is None:
            raise SystemExit("--id required for done")
        conn.execute("UPDATE items SET status='done' WHERE id=?", (args.item_id,))
        conn.commit()
        print(json.dumps({"id": args.item_id, "status": "done"}))
    elif args.action == "list":
        rows = conn.execute("SELECT id, kind, title, status, created_at FROM items ORDER BY id DESC LIMIT 25").fetchall()
        print(json.dumps([{"id": r[0], "kind": r[1], "title": r[2], "status": r[3], "created_at": r[4]} for r in rows], indent=2))
    conn.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Shadow Swarm v2 (Kepler Native) CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="Validate token caps and native-only rules").set_defaults(func=cmd_validate)
    sub.add_parser("budget", help="Show estimated token footprint vs v1").set_defaults(func=cmd_budget)

    p_pack = sub.add_parser("context-pack", help="Emit stripped minimal context snippet")
    p_pack.add_argument("paths", nargs="+")
    p_pack.add_argument("--max-lines", type=int, default=80)
    p_pack.set_defaults(func=cmd_context_pack)

    p_state = sub.add_parser("state", help="Manage native local SQLite task/idea state")
    p_state.add_argument("action", choices=["init", "add", "list", "done"])
    p_state.add_argument("title", nargs="?")
    p_state.add_argument("--kind", default="dev", choices=["dev", "creative", "decision"])
    p_state.add_argument("--id", dest="item_id", type=int)
    p_state.set_defaults(func=cmd_state)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
