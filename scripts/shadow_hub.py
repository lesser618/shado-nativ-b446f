#!/usr/bin/env python3
"""Shadow Swarm v2.5 local dashboard and JSON API bound strictly to 127.0.0.1."""

from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import parse_qs, urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from swarm_ctl import (  # noqa: E402
    VALID_KINDS,
    build_handoff,
    compute_metrics,
    get_db_path,
    list_repos,
    list_sprints,
    open_db,
    search_memos,
)

LOOPBACK_HOST = "127.0.0.1"
DONE_RE = re.compile(r"^/api/items/(\d+)/done$")
PROMOTE_RE = re.compile(r"^/api/items/(\d+)/promote$")

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Shadow Swarm v2.5 — Local Hub</title>
<style>
  body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; background: #0f1117; color: #e5e7eb; max-width: 820px; margin: 2rem auto; padding: 0 1rem; }
  h1 { font-size: 1.25rem; color: #7dd3fc; margin-bottom: .25rem; }
  h2 { font-size: .95rem; color: #93c5fd; margin: 1.25rem 0 .5rem; }
  .hdr { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 1rem; }
  .sub { color: #9ca3af; font-size: .85rem; }
  .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: .5rem; margin-bottom: 1rem; }
  .stat { background: #151922; border: 1px solid #262b38; border-radius: 6px; padding: .55rem .7rem; }
  .stat-k { font-size: .72rem; color: #9ca3af; text-transform: uppercase; }
  .stat-v { font-size: 1.05rem; color: #f9fafb; margin-top: .15rem; }
  .roles { font-size: .78rem; color: #9ca3af; margin-bottom: .75rem; }
  .repos { display: flex; flex-wrap: wrap; gap: .4rem; margin-bottom: 1rem; }
  .repo-badge { font-size: .76rem; background: #151922; border: 1px solid #262b38; border-radius: 999px; padding: .2rem .6rem; color: #93c5fd; }
  .repo-badge.missing { border-color: #7f1d1d; color: #fca5a5; }
  .tabs { display: flex; gap: .4rem; margin-bottom: 1rem; flex-wrap: wrap; }
  .tab { background: #181c25; color: #cbd5e1; border: 1px solid #303645; border-radius: 6px; padding: .35rem .7rem; cursor: pointer; font: inherit; }
  .tab.active { background: #1d4ed8; border-color: #2563eb; color: #ffffff; }
  form { display: flex; gap: .5rem; flex-wrap: wrap; margin-bottom: 1.25rem; }
  input, select, button { background: #181c25; color: #e5e7eb; border: 1px solid #303645; border-radius: 6px; padding: .45rem .65rem; font: inherit; }
  input[name=title] { flex: 2 1 220px; }
  input[name=notes] { flex: 2 1 180px; }
  #memoSearch { width: 100%; box-sizing: border-box; margin-bottom: .6rem; }
  button { background: #1d4ed8; border-color: #2563eb; cursor: pointer; }
  button.promote { background: #0f766e; border-color: #14b8a6; }
  button.copy-prompt { background: #4338ca; border-color: #6366f1; }
  .actions { display: flex; gap: .4rem; flex-shrink: 0; }
  .item { display: flex; justify-content: space-between; align-items: center; gap: .75rem; padding: .65rem .8rem; border: 1px solid #262b38; border-radius: 6px; margin-bottom: .5rem; background: #151922; }
  .done { opacity: .55; text-decoration: line-through; }
  .meta { font-size: .78rem; color: #9ca3af; }
</style>
</head>
<body>
  <header class="hdr">
    <div>
      <h1>Shadow Swarm v2.5</h1>
      <div class="sub">100% Native Local Hub (127.0.0.1 + SQLite WAL)</div>
    </div>
    <button id="copyHandoffBtn" type="button" class="copy-prompt">Copy Kepler Handoff</button>
  </header>
  <div id="summary" class="summary"></div>
  <div id="roles" class="roles"></div>
  <div id="repos" class="repos"></div>
  <form id="addForm">
    <input name="title" placeholder="Task or idea title..." required>
    <select name="kind"><option value="dev">dev</option><option value="creative">creative</option><option value="decision">decision</option></select>
    <input name="notes" placeholder="Notes (optional)">
    <button type="submit">Add</button>
  </form>
  <div id="tabs" class="tabs">
    <button type="button" class="tab active" data-kind="all">All</button>
    <button type="button" class="tab" data-kind="dev">Dev</button>
    <button type="button" class="tab" data-kind="creative">Creative</button>
    <button type="button" class="tab" data-kind="decision">Decision</button>
  </div>
  <div id="items"></div>
  <h2>Creative Sprints</h2>
  <div id="sprints"></div>
  <h2>FTS5 Memos &amp; ADRs</h2>
  <input id="memoSearch" type="search" placeholder="Live search FTS5 memos & ADRs...">
  <div id="memos"></div>
<script>
let activeKind = 'all';
let cachedItems = [];

function renderSummary(m) {
  const summary = document.getElementById('summary');
  const cards = [
    ['Runs', m.total_runs],
    ['Tokens', m.total_tokens],
    ['Open Dev', m.open_dev],
    ['Open Creative', m.open_creative],
  ];
  summary.replaceChildren(...cards.map(([label, val]) => {
    const box = document.createElement('div');
    box.className = 'stat';
    const k = document.createElement('div');
    k.className = 'stat-k';
    k.textContent = label;
    const v = document.createElement('div');
    v.className = 'stat-v';
    v.textContent = String(val);
    box.append(k, v);
    return box;
  }));
  const parts = Object.entries(m.by_role || {}).map(
    ([role, info]) => `${role}: ${info.runs} runs (${info.total_tokens} tok)`
  );
  document.getElementById('roles').textContent = parts.join(' • ');
}

function renderRepos(repos) {
  const root = document.getElementById('repos');
  if (!repos || !repos.length) {
    const empty = document.createElement('span');
    empty.className = 'repo-badge';
    empty.textContent = 'No linked repos';
    root.replaceChildren(empty);
    return;
  }
  root.replaceChildren(...repos.map((r) => {
    const badge = document.createElement('span');
    badge.className = r.exists ? 'repo-badge' : 'repo-badge missing';
    const state = !r.exists ? 'missing' : (r.is_git ? 'git' : 'dir');
    badge.textContent = `${r.name} (${state})`;
    badge.title = r.path;
    return badge;
  }));
}

function renderItems() {
  const root = document.getElementById('items');
  root.replaceChildren();
  const rows = activeKind === 'all' ? cachedItems : cachedItems.filter((r) => r.kind === activeKind);
  for (const r of rows) {
    const row = document.createElement('div');
    row.className = 'item';
    const left = document.createElement('div');
    const title = document.createElement('div');
    if (r.status === 'done') title.className = 'done';
    title.textContent = `[${r.kind}] ${r.title}`;
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = `#${r.id} • ${r.status}` + (r.notes ? ` • ${r.notes}` : '');
    left.append(title, meta);
    row.append(left);
    if (r.status !== 'done') {
      const actions = document.createElement('div');
      actions.className = 'actions';
      if (r.kind === 'creative') {
        const promoteBtn = document.createElement('button');
        promoteBtn.type = 'button';
        promoteBtn.className = 'promote';
        promoteBtn.textContent = 'Promote → Dev';
        promoteBtn.onclick = async () => { await fetch(`/api/items/${r.id}/promote`, {method:'POST'}); load(); };
        actions.append(promoteBtn);
      }
      const doneBtn = document.createElement('button');
      doneBtn.type = 'button';
      doneBtn.textContent = 'Done';
      doneBtn.onclick = async () => { await fetch(`/api/items/${r.id}/done`, {method:'POST'}); load(); };
      actions.append(doneBtn);
      row.append(actions);
    }
    root.append(row);
  }
}

async function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand('copy');
  ta.remove();
}

function renderSprints(sprints) {
  const root = document.getElementById('sprints');
  if (!sprints || !sprints.length) {
    const empty = document.createElement('div');
    empty.className = 'meta';
    empty.textContent = 'No sprints saved yet';
    root.replaceChildren(empty);
    return;
  }
  root.replaceChildren(...sprints.map((s) => {
    const row = document.createElement('div');
    row.className = 'item';
    const left = document.createElement('div');
    const title = document.createElement('div');
    title.textContent = `[sprint] ${s.title}`;
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = `${s.slug}` + (s.audience ? ` • ${s.audience}` : '') + (s.constraint ? ` • ${s.constraint}` : '');
    left.append(title, meta);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'copy-prompt';
    btn.textContent = 'Copy Builder Prompt';
    btn.onclick = async () => {
      await copyText(s.prompt || '');
      btn.textContent = 'Copied!';
      setTimeout(() => { btn.textContent = 'Copy Builder Prompt'; }, 1200);
    };
    row.append(left, btn);
    return row;
  }));
}

function renderMemos(memos) {
  const root = document.getElementById('memos');
  if (!memos || !memos.length) {
    const empty = document.createElement('div');
    empty.className = 'meta';
    empty.textContent = 'No matching memos';
    root.replaceChildren(empty);
    return;
  }
  root.replaceChildren(...memos.map((m) => {
    const row = document.createElement('div');
    row.className = 'item';
    const left = document.createElement('div');
    const title = document.createElement('div');
    title.textContent = m.topic;
    const body = document.createElement('div');
    body.className = 'meta';
    body.textContent = m.body;
    left.append(title, body);
    row.append(left);
    return row;
  }));
}

async function fetchMemos(q) {
  const qs = q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : '';
  const res = await fetch(`/api/memos${qs}`);
  renderMemos(await res.json());
}

async function load() {
  const q = document.getElementById('memoSearch').value;
  const qs = q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : '';
  const [itemsRes, metricsRes, reposRes, sprintsRes, memosRes] = await Promise.all([
    fetch('/api/items'),
    fetch('/api/metrics'),
    fetch('/api/repos'),
    fetch('/api/sprints'),
    fetch(`/api/memos${qs}`),
  ]);
  cachedItems = await itemsRes.json();
  renderSummary(await metricsRes.json());
  renderRepos(await reposRes.json());
  renderItems();
  renderSprints(await sprintsRes.json());
  renderMemos(await memosRes.json());
}

document.getElementById('copyHandoffBtn').onclick = async (e) => {
  const btn = e.currentTarget;
  const res = await fetch('/api/handoff');
  const data = await res.json();
  await copyText(data.handoff || '');
  btn.textContent = `Copied (${data.word_count}w)!`;
  setTimeout(() => { btn.textContent = 'Copy Kepler Handoff'; }, 1200);
};

document.getElementById('memoSearch').addEventListener('input', (e) => {
  fetchMemos(e.target.value);
});

for (const btn of document.querySelectorAll('#tabs .tab')) {
  btn.onclick = () => {
    activeKind = btn.dataset.kind;
    for (const b of document.querySelectorAll('#tabs .tab')) b.classList.toggle('active', b === btn);
    renderItems();
  };
}

document.getElementById('addForm').onsubmit = async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  await fetch('/api/items', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({title: fd.get('title'), kind: fd.get('kind'), notes: fd.get('notes')})
  });
  e.target.reset();
  load();
};
load();
</script>
</body>
</html>
"""


class ShadowHubServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying local SQLite path and logging mode."""

    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], RequestHandlerClass: type[BaseHTTPRequestHandler], db_path: Path, quiet: bool = False) -> None:
        if server_address[0] != LOOPBACK_HOST:
            raise ValueError(f"shadow_hub must bind strictly to {LOOPBACK_HOST}")
        self.db_path = db_path
        self.quiet = quiet
        super().__init__(server_address, RequestHandlerClass)


class ShadowHubHandler(BaseHTTPRequestHandler):
    """HTTP handler for the local dashboard and JSON item/metrics/repos/memos/sprints endpoints."""

    server: ShadowHubServer

    def log_message(self, format: str, *args: Any) -> None:
        if not getattr(self.server, "quiet", False):
            super().log_message(format, *args)

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        if path == "/":
            self._send_html(200, DASHBOARD_HTML)
        elif path == "/api/health":
            self._send_json(200, {"status": "ok", "host": LOOPBACK_HOST, "db": str(self.server.db_path)})
        elif path == "/api/metrics":
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                metrics = compute_metrics(conn)
            self._send_json(200, metrics)
        elif path == "/api/repos":
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                repos = list_repos(conn)
            self._send_json(200, repos)
        elif path == "/api/memos":
            query = (params.get("q") or [""])[0]
            raw_limit = (params.get("limit") or ["20"])[0]
            try:
                limit = max(1, min(100, int(raw_limit)))
            except ValueError:
                limit = 20
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                memos = search_memos(conn, query, limit=limit)
            self._send_json(200, memos)
        elif path == "/api/sprints":
            self._send_json(200, list_sprints(self.server.db_path))
        elif path == "/api/handoff":
            raw_max = (params.get("max_words") or ["250"])[0]
            try:
                max_words = max(1, min(250, int(raw_max)))
            except ValueError:
                max_words = 250
            self._send_json(200, build_handoff(db_path=self.server.db_path, max_words=max_words))
        elif path == "/api/items":
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                rows = conn.execute(
                    "SELECT id, kind, title, notes, status, created_at FROM items ORDER BY id DESC"
                ).fetchall()
            self._send_json(200, [
                {"id": r[0], "kind": r[1], "title": r[2], "notes": r[3], "status": r[4], "created_at": r[5]}
                for r in rows
            ])
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/api/items":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(max(0, length)).decode("utf-8")
                data = json.loads(raw or "{}")
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"error": "Invalid JSON body"})
                return
            if not isinstance(data, dict):
                self._send_json(400, {"error": "JSON object required"})
                return
            title = str(data.get("title", "")).strip()
            kind = str(data.get("kind", "dev")).strip()
            notes = str(data.get("notes", "")).strip()
            if not title:
                self._send_json(400, {"error": "title is required"})
                return
            if kind not in VALID_KINDS:
                self._send_json(400, {"error": f"kind must be one of {VALID_KINDS}"})
                return
            now = datetime.now(timezone.utc).isoformat()
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                cur = conn.execute(
                    "INSERT INTO items(kind, title, notes, status, created_at) VALUES (?, ?, ?, 'open', ?)",
                    (kind, title, notes, now),
                )
                conn.commit()
                item_id = cur.lastrowid
            self._send_json(201, {
                "id": item_id,
                "kind": kind,
                "title": title,
                "notes": notes,
                "status": "open",
                "created_at": now,
            })
            return

        done_match = DONE_RE.match(path)
        if done_match:
            item_id = int(done_match.group(1))
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                cur = conn.execute("UPDATE items SET status='done' WHERE id=?", (item_id,))
                conn.commit()
                updated = cur.rowcount
            if updated == 0:
                self._send_json(404, {"error": f"Item {item_id} not found"})
                return
            self._send_json(200, {"id": item_id, "status": "done"})
            return

        promote_match = PROMOTE_RE.match(path)
        if promote_match:
            item_id = int(promote_match.group(1))
            with contextlib.closing(open_db(self.server.db_path)) as conn:
                row = conn.execute(
                    "SELECT id, kind, title, notes, status, created_at FROM items WHERE id=?",
                    (item_id,),
                ).fetchone()
                if row is None:
                    self._send_json(404, {"error": f"Item {item_id} not found"})
                    return
                if row[4] != "open" or row[1] != "creative":
                    self._send_json(409, {"error": "Only open creative items can be promoted to dev"})
                    return
                conn.execute("UPDATE items SET kind='dev' WHERE id=?", (item_id,))
                conn.commit()
            self._send_json(200, {
                "id": row[0],
                "kind": "dev",
                "title": row[2],
                "notes": row[3],
                "status": row[4],
                "created_at": row[5],
            })
            return

        self._send_json(404, {"error": "Not found"})


def create_server(port: int = 8765, db_path: Path | None = None, quiet: bool = False) -> ShadowHubServer:
    """Create a ShadowHubServer bound strictly to 127.0.0.1."""
    resolved = db_path or get_db_path()
    with contextlib.closing(open_db(resolved)):
        pass
    return ShadowHubServer((LOOPBACK_HOST, port), ShadowHubHandler, db_path=resolved, quiet=quiet)


def main() -> int:
    parser = argparse.ArgumentParser(description="Shadow Swarm v2.5 Local HTTP Hub (127.0.0.1 only)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args()
    server = create_server(port=args.port, db_path=args.db)
    actual_port = server.server_address[1]
    print(f"Shadow Hub listening on http://{LOOPBACK_HOST}:{actual_port} (db={server.db_path})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
