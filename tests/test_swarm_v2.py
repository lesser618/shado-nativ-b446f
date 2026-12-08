#!/usr/bin/env python3
"""Unit tests for Shadow Swarm v2.5 (validate, context-pack, sanitize, handoff, state, memo FTS5, sprints, ADRs, runs/stats, repos, hooks, doctor, shadow_hub)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from shadow_hub import create_server  # noqa: E402
from swarm_ctl import check_staged_repo, est_tokens, sanitize_text, validate_repo  # noqa: E402


def _run_cli(*args: str, env: dict[str, str] | None = None, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "swarm_ctl.py"), *args],
        cwd=ROOT,
        env=merged_env,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _http_json(url: str, method: str = "GET", payload: dict[str, object] | None = None) -> tuple[int, object]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = Request(url, data=data, method=method, headers=headers)
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _git_init(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)


class ShadowSwarmV2Tests(unittest.TestCase):
    def test_validate_passes_and_catches_violations(self) -> None:
        proc = _run_cli("validate")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        body = json.loads(proc.stdout)
        self.assertEqual(body["status"], "PASS")
        self.assertEqual(body["errors"], [])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            shutil.copy2(ROOT / "AGENTS.md", tmp_root / "AGENTS.md")
            shutil.copytree(ROOT / ".agents", tmp_root / ".agents")
            bad_agent = tmp_root / ".agents" / "agents" / "muse.md"
            bad_text = bad_agent.read_text(encoding="utf-8")
            bad_text = bad_text.replace("- list_dir", "- list_dir\n  - write_to_file\n  - bad_tool")
            bad_text += f"\nUse {'supa' + 'base'} backend.\n"
            bad_agent.write_text(bad_text, encoding="utf-8")

            errs = validate_repo(tmp_root)
            joined = "\n".join(errs)
            self.assertIn("invalid tool(s)", joined)
            self.assertIn("read-only", joined)
            self.assertIn("forbidden dependency", joined)

    def test_context_pack_skeleton_cuts_tokens_over_65_pct(self) -> None:
        target = ROOT / "scripts" / "swarm_ctl.py"
        raw_tokens = est_tokens(target.read_text(encoding="utf-8"))
        proc = _run_cli("context-pack", str(target), "--skeleton", "--max-lines", "120")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("def cmd_validate", proc.stdout)
        self.assertIn("def extract_skeleton", proc.stdout)
        skel_tokens = est_tokens(proc.stdout)
        reduction = 1.0 - (skel_tokens / raw_tokens)
        self.assertGreater(reduction, 0.65, f"Expected >65% reduction, got {reduction:.2%}")

    def test_state_cli_and_diff_pack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "state.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            init_res = _run_cli("state", "init", env=env)
            self.assertEqual(init_res.returncode, 0, init_res.stderr)
            self.assertEqual(json.loads(init_res.stdout)["status"], "READY")

            add_res = _run_cli(
                "state", "add", "Test WAL item", "--kind", "decision", "--notes", "native note", env=env
            )
            self.assertEqual(add_res.returncode, 0, add_res.stderr)
            created = json.loads(add_res.stdout)
            self.assertEqual(created["kind"], "decision")
            self.assertEqual(created["notes"], "native note")

            list_res = _run_cli("state", "list", env=env)
            self.assertEqual(list_res.returncode, 0, list_res.stderr)
            items = json.loads(list_res.stdout)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["status"], "open")

            done_res = _run_cli("state", "done", "--id", str(created["id"]), env=env)
            self.assertEqual(done_res.returncode, 0, done_res.stderr)
            self.assertEqual(json.loads(done_res.stdout)["status"], "done")

            diff_res = _run_cli("diff-pack", "--context", "2", "--max-tokens", "200")
            self.assertEqual(diff_res.returncode, 0, diff_res.stderr)
            self.assertLessEqual(est_tokens(diff_res.stdout), 200)

    def test_memo_fts5_set_search_list_and_upsert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "memo.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            set1 = _run_cli("memo", "set", "architecture", "SQLite WAL and FTS5 local memory v2.2", env=env)
            self.assertEqual(set1.returncode, 0, set1.stderr)
            self.assertEqual(json.loads(set1.stdout)["topic"], "architecture")

            set2 = _run_cli("memo", "set", "architecture", "Updated FTS5 memory engine v2.2", env=env)
            self.assertEqual(set2.returncode, 0, set2.stderr)

            set3 = _run_cli("memo", "set", "ui-design", "Filter tabs and promote flow in hub", env=env)
            self.assertEqual(set3.returncode, 0, set3.stderr)

            set4 = _run_cli("memo", "set", "testing", "Local unittest and FTS5 search checks", env=env)
            self.assertEqual(set4.returncode, 0, set4.stderr)

            listed = _run_cli("memo", "list", env=env)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            all_memos = json.loads(listed.stdout)
            self.assertEqual(len(all_memos), 3)
            arch = [m for m in all_memos if m["topic"] == "architecture"]
            self.assertEqual(len(arch), 1)
            self.assertEqual(arch[0]["body"], "Updated FTS5 memory engine v2.2")

            searched = _run_cli("memo", "search", "FTS5", "--limit", "1", env=env)
            self.assertEqual(searched.returncode, 0, searched.stderr)
            hits = json.loads(searched.stdout)
            self.assertEqual(len(hits), 1)
            self.assertIn("FTS5", hits[0]["body"])

            punct_search = _run_cli("memo", "search", "v2.2", "--limit", "5", env=env)
            self.assertEqual(punct_search.returncode, 0, punct_search.stderr)
            punct_hits = json.loads(punct_search.stdout)
            self.assertEqual(len(punct_hits), 1)
            self.assertEqual(punct_hits[0]["topic"], "architecture")

    def test_sprint_new_list_and_export_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "sprints.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            res = _run_cli(
                "sprint",
                "new",
                "Local Cockpit Search",
                "--audience",
                "solo devs",
                "--constraint",
                "stdlib only under 150 lines",
                env=env,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            created = json.loads(res.stdout)
            self.assertEqual(created["slug"], "local-cockpit-search")
            sprint_file = db_path.parent / "sprints" / "local-cockpit-search.md"
            self.assertEqual(Path(created["path"]), sprint_file)
            self.assertTrue(sprint_file.is_file())

            md_text = sprint_file.read_text(encoding="utf-8")
            for heading in (
                "## Tension",
                "## 3 Angles: Safe / Sharp / Wild",
                "## Chosen Pick",
                "## 1-Hour Prototype Spec",
            ):
                self.assertIn(heading, md_text)

            # Verify a creative item was logged in SQLite
            items = json.loads(_run_cli("state", "list", env=env).stdout)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["kind"], "creative")
            self.assertEqual(items[0]["title"], "Local Cockpit Search")
            self.assertIn("sprint:local-cockpit-search", items[0]["notes"])

            # Verify sprint list returns the sprint and prompt
            listed = json.loads(_run_cli("sprint", "list", env=env).stdout)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["slug"], "local-cockpit-search")

            # Verify sprint export --to-prompt <= 150 words and has 4-part structure
            exp = _run_cli("sprint", "export", "local-cockpit-search", "--to-prompt", env=env)
            self.assertEqual(exp.returncode, 0, exp.stderr)
            prompt = exp.stdout.strip()
            self.assertLessEqual(len(prompt.split()), 150)
            self.assertIn("Sharp -", prompt)
            for label in ("Goal:", "Files:", "Constraints:", "Done-When:"):
                self.assertIn(label, prompt)
            self.assertIn(" | ", prompt)

            # Long spec still caps cleanly <= 150 words
            long_goal = " ".join(["word"] * 220)
            sprint_file.write_text(
                md_text.replace("Ship local prototype for Local Cockpit Search.", long_goal),
                encoding="utf-8",
            )
            exp_long = _run_cli("sprint", "export", "local-cockpit-search", "--to-prompt", env=env)
            self.assertEqual(exp_long.returncode, 0, exp_long.stderr)
            self.assertLessEqual(len(exp_long.stdout.split()), 150)
            for label in ("Goal:", "Files:", "Constraints:", "Done-When:"):
                self.assertIn(label, exp_long.stdout)

    def test_adr_add_numbering_override_and_fts5_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            db_path = tmp_root / "adr.db"
            adr_dir = tmp_root / "custom-adrs"
            env = {"SHADOW_DB_PATH": str(db_path), "SHADOW_ADR_DIR": str(adr_dir)}

            r1 = _run_cli(
                "adr",
                "add",
                "Use SQLite WAL",
                "--decision",
                "Store local state in SQLite WAL with busy_timeout 5000ms.",
                "--tradeoff",
                "Single-writer lock under heavy concurrent bursts.",
                env=env,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            a1 = json.loads(r1.stdout)
            self.assertEqual(a1["id"], "001")
            p1 = adr_dir / "001-use-sqlite-wal.md"
            self.assertEqual(Path(a1["path"]), p1)
            self.assertTrue(p1.is_file())
            self.assertIn("## Decision", p1.read_text(encoding="utf-8"))
            self.assertIn("## Tradeoff", p1.read_text(encoding="utf-8"))
            self.assertLess(est_tokens(a1["memo_summary"]), 40)
            self.assertLess(len(a1["memo_summary"].split()), 40)

            long_decision = " ".join(["deterministic"] * 60)
            r2 = _run_cli(
                "adr",
                "add",
                "Bind Loopback Only",
                "--decision",
                long_decision,
                "--tradeoff",
                "Requires SSH tunnel for remote access.",
                env=env,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            a2 = json.loads(r2.stdout)
            self.assertEqual(a2["id"], "002")
            self.assertTrue((adr_dir / "002-bind-loopback-only.md").is_file())
            self.assertLess(est_tokens(a2["memo_summary"]), 40)
            self.assertLess(len(a2["memo_summary"].split()), 40)

            # Indexed in FTS5 memos
            hits = json.loads(_run_cli("memo", "search", "SQLite", env=env).stdout)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["topic"], "adr-001-use-sqlite-wal")

            listed_adrs = json.loads(_run_cli("adr", "list", env=env).stdout)
            self.assertEqual([x["id"] for x in listed_adrs], ["001", "002"])

    def test_log_run_and_stats_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "runs.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            _run_cli("state", "add", "Build FTS5 memos", "--kind", "dev", env=env)
            _run_cli("state", "add", "Name new workflow", "--kind", "creative", env=env)

            r1 = _run_cli("log-run", "--role", "partner", "--in", "120", "--out", "80", "--task", "Triage task", env=env)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(json.loads(r1.stdout)["role"], "partner")

            r2 = _run_cli("log-run", "--role", "builder", "--in", "300", "--out", "200", "--task", "Implement v2.4", env=env)
            self.assertEqual(r2.returncode, 0, r2.stderr)

            r3 = _run_cli("log-run", "--role", "muse", "--in", "50", "--out", "50", "--task", "Brainstorm tabs", env=env)
            self.assertEqual(r3.returncode, 0, r3.stderr)

            bad = _run_cli("log-run", "--role", "builder", "--in", "-1", "--out", "10", "--task", "Bad", env=env)
            self.assertNotEqual(bad.returncode, 0)

            stats_res = _run_cli("stats", env=env)
            self.assertEqual(stats_res.returncode, 0, stats_res.stderr)
            stats = json.loads(stats_res.stdout)
            self.assertEqual(stats["total_runs"], 3)
            self.assertEqual(stats["total_tokens"], 800)
            self.assertEqual(stats["by_role"]["partner"]["runs"], 1)
            self.assertEqual(stats["by_role"]["partner"]["total_tokens"], 200)
            self.assertEqual(stats["by_role"]["builder"]["total_tokens"], 500)
            self.assertEqual(stats["by_role"]["muse"]["total_tokens"], 100)
            self.assertEqual(stats["open_dev"], 1)
            self.assertEqual(stats["open_creative"], 1)

    def test_link_repo_and_repos_cli(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root_tmp = Path(tmp)
            db_path = root_tmp / "repos.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            git_repo = root_tmp / "alpha-git"
            git_repo.mkdir()
            _git_init(git_repo)
            (git_repo / ".gitignore").write_text("*.log", encoding="utf-8")

            plain_dir = root_tmp / "beta-plain"
            plain_dir.mkdir()

            res1 = _run_cli("link-repo", str(git_repo), env=env)
            self.assertEqual(res1.returncode, 0, res1.stderr)
            body1 = json.loads(res1.stdout)
            self.assertEqual(body1["name"], "alpha-git")
            self.assertTrue((git_repo / "AGENTS.md").exists())
            self.assertTrue((git_repo / ".agents" / "agents" / "builder.md").exists())
            self.assertTrue((git_repo / "scripts" / "swarm_ctl.py").exists())
            self.assertFalse((git_repo / ".shadow").exists())
            gi_lines = (git_repo / ".gitignore").read_text(encoding="utf-8").splitlines()
            self.assertIn(".shadow/", gi_lines)

            # Re-link with --copy should stay idempotent on .gitignore and rows
            res1b = _run_cli("link-repo", str(git_repo), "--copy", env=env)
            self.assertEqual(res1b.returncode, 0, res1b.stderr)
            body1b = json.loads(res1b.stdout)
            self.assertEqual(body1b["mode"], "copy")
            self.assertFalse(body1b["gitignore_updated"])
            self.assertFalse((git_repo / "scripts" / "swarm_ctl.py").is_symlink())

            res2 = _run_cli("link-repo", str(plain_dir), "--copy", env=env)
            self.assertEqual(res2.returncode, 0, res2.stderr)

            repos_res = _run_cli("repos", env=env)
            self.assertEqual(repos_res.returncode, 0, repos_res.stderr)
            repos = json.loads(repos_res.stdout)
            self.assertEqual(len(repos), 2)
            by_name = {r["name"]: r for r in repos}
            self.assertTrue(by_name["alpha-git"]["exists"])
            self.assertTrue(by_name["alpha-git"]["is_git"])
            self.assertTrue(by_name["beta-plain"]["exists"])
            self.assertFalse(by_name["beta-plain"]["is_git"])

            shutil.rmtree(plain_dir)
            repos_after = json.loads(_run_cli("repos", env=env).stdout)
            by_name_after = {r["name"]: r for r in repos_after}
            self.assertFalse(by_name_after["beta-plain"]["exists"])
            self.assertFalse(by_name_after["beta-plain"]["is_git"])

    def test_check_staged_and_install_hooks(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "hook-repo"
            repo.mkdir()
            _git_init(repo)

            # Clean file passes fast (<100ms in-process)
            (repo / "clean.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "clean.py"], check=True)
            rc_clean, payload_clean = check_staged_repo(repo)
            self.assertEqual(rc_clean, 0, payload_clean)
            self.assertEqual(payload_clean["status"], "PASS")
            self.assertLess(payload_clean["elapsed_ms"], 100.0)

            # Allowlisted file with forbidden dep word does not fail forbidden check
            (repo / "AGENTS.md").write_text(f"# Rules\nNo {'supa' + 'base'}.\n", encoding="utf-8")

            # Staged JS/TS/Py violations: secrets, forbidden deps, and marker comments
            secret_lines = [
                f'k1 = "{"sk" + "-test12345"}"',
                f'k2 = "{"ghp" + "_abc123"}"',
                f'k3 = "{"AI" + "zaSyDemo123"}"',
                f'k4 = "-----{"BEGIN PRIVATE " + "KEY"}-----"',
                f'{"pass" + "word"}="hunter2"',
                f'{"api_" + "key"}="xyz"',
                f'dep = "{"cloud" + "flare"}"',
                f'# {"TO" + "DO"}: remove marker',
            ]
            (repo / "bad.py").write_text("\n".join(secret_lines) + "\n", encoding="utf-8")
            (repo / "app.ts").write_text(f'// {"FIX" + "ME"}: later\nconst x = 1;\n', encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "AGENTS.md", "bad.py", "app.ts"], check=True)

            chk = _run_cli("check-staged", "--repo", str(repo))
            self.assertEqual(chk.returncode, 1)
            chk_body = json.loads(chk.stdout)
            kinds = {v["kind"] for v in chk_body["violations"]}
            for expected in (
                "secret-sk",
                "secret-ghp",
                "secret-google",
                "secret-private-key",
                "secret-password",
                "secret-api-key",
                f"forbidden-dep:{'cloud' + 'flare'}",
                "deferred-marker",
            ):
                self.assertIn(expected, kinds)
            self.assertFalse(any(v["file"] == "AGENTS.md" for v in chk_body["violations"]))

            # --allow-todo suppresses deferred-marker in JS/TS/Py while keeping secrets/deps
            rc_allow, body_allow = check_staged_repo(repo, allow_todo=True)
            self.assertEqual(rc_allow, 1)
            self.assertNotIn("deferred-marker", {v["kind"] for v in body_allow["violations"]})
            self.assertFalse(any(v["file"] == "app.ts" for v in body_allow["violations"]))

            # install-hooks writes LF pre-commit hook via git rev-parse --git-path hooks
            hook_res = _run_cli("install-hooks", "--repo", str(repo))
            self.assertEqual(hook_res.returncode, 0, hook_res.stderr)
            hook_body = json.loads(hook_res.stdout)
            hook_path = Path(hook_body["hook"])
            self.assertTrue(hook_path.is_file())
            raw = hook_path.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            self.assertIn(b"check-staged", raw)
            self.assertIn(b"validate", raw)
            self.assertTrue(os.access(hook_path, os.X_OK))

    def test_doctor_and_hub_repos_endpoint(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root_tmp = Path(tmp)
            db_path = root_tmp / "doctor.db"
            env = {"SHADOW_DB_PATH": str(db_path)}

            linked = root_tmp / "proj-one"
            linked.mkdir()
            _git_init(linked)
            self.assertEqual(_run_cli("link-repo", str(linked), "--copy", env=env).returncode, 0)

            doc_res = _run_cli("doctor", env=env)
            self.assertEqual(doc_res.returncode, 0, doc_res.stderr)
            doc = json.loads(doc_res.stdout)
            self.assertEqual(doc["status"], "PASS")
            self.assertTrue(doc["python"]["ok"])
            self.assertTrue(doc["fts5"]["ok"])
            self.assertTrue(doc["git"]["available"])
            self.assertTrue(doc["git"]["branch"])
            self.assertIn("available", doc["agy"])
            self.assertEqual(doc["validate"]["status"], "PASS")
            self.assertEqual(doc["linked_repos_count"], 1)
            self.assertEqual(len(doc["linked_repos"]), 1)
            self.assertEqual(doc["linked_repos"][0]["name"], "proj-one")
            self.assertTrue(doc["linked_repos"][0]["is_git"])

    def test_shadow_hub_ephemeral_port_health_metrics_promote_sprints_memos_and_crud(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_root = Path(tmp)
            db_path = tmp_root / "hub.db"
            adr_dir = tmp_root / "adrs"
            env = {"SHADOW_DB_PATH": str(db_path), "SHADOW_ADR_DIR": str(adr_dir)}
            _run_cli("log-run", "--role", "builder", "--in", "150", "--out", "100", "--task", "Hub check", env=env)
            _run_cli("memo", "set", "fts-guide", "Fast local FTS5 search v2.4", env=env)
            _run_cli(
                "adr",
                "add",
                "Ephemeral Hub Port",
                "--decision",
                "Use port 0 in tests on 127.0.0.1.",
                "--tradeoff",
                "Port changes per test run.",
                env=env,
            )
            _run_cli("sprint", "new", "Live Search Sprint", "--audience", "builders", "--constraint", "native only", env=env)
            linked = tmp_root / "hub-repo"
            linked.mkdir()
            _git_init(linked)
            _run_cli("link-repo", str(linked), "--copy", env=env)

            server = create_server(port=0, db_path=db_path, quiet=True)
            host, port = server.server_address
            self.assertEqual(host, "127.0.0.1")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                with urlopen(f"{base}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("Shadow Swarm v2.5", html)
                    self.assertIn("Copy Kepler Handoff", html)
                    self.assertIn("/api/handoff", html)
                    self.assertIn('id="summary"', html)
                    self.assertIn('id="repos"', html)
                    self.assertIn('id="memoSearch"', html)
                    self.assertIn('id="sprints"', html)
                    self.assertIn("/api/repos", html)
                    self.assertIn("/api/memos", html)
                    self.assertIn("/api/sprints", html)
                    self.assertIn("Copy Builder Prompt", html)
                    for tab in ("All", "Dev", "Creative", "Decision"):
                        self.assertIn(tab, html)
                    self.assertIn("Promote → Dev", html)

                status, health = _http_json(f"{base}/api/health")
                self.assertEqual(status, 200)
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["host"], "127.0.0.1")

                status, repos = _http_json(f"{base}/api/repos")
                self.assertEqual(status, 200)
                self.assertEqual(len(repos), 1)
                self.assertEqual(repos[0]["name"], "hub-repo")
                self.assertTrue(repos[0]["exists"])
                self.assertTrue(repos[0]["is_git"])

                status, memos_all = _http_json(f"{base}/api/memos")
                self.assertEqual(status, 200)
                self.assertEqual(len(memos_all), 2)

                status, memos_hit = _http_json(f"{base}/api/memos?q={quote('v2.4')}")
                self.assertEqual(status, 200)
                self.assertEqual(len(memos_hit), 1)
                self.assertEqual(memos_hit[0]["topic"], "fts-guide")

                status, memos_adr = _http_json(f"{base}/api/memos?q=Ephemeral")
                self.assertEqual(status, 200)
                self.assertEqual(len(memos_adr), 1)
                self.assertEqual(memos_adr[0]["topic"], "adr-001-ephemeral-hub-port")

                status, sprints = _http_json(f"{base}/api/sprints")
                self.assertEqual(status, 200)
                self.assertEqual(len(sprints), 1)
                self.assertEqual(sprints[0]["slug"], "live-search-sprint")
                self.assertIn("Goal:", sprints[0]["prompt"])
                self.assertLessEqual(len(sprints[0]["prompt"].split()), 150)

                status, handoff = _http_json(f"{base}/api/handoff")
                self.assertEqual(status, 200)
                self.assertIn("handoff", handoff)
                self.assertIn("word_count", handoff)
                self.assertLessEqual(handoff["word_count"], 250)
                self.assertEqual(handoff["word_count"], len(handoff["handoff"].split()))
                self.assertIn("Branch:", handoff["handoff"])
                self.assertIn("Live Search Sprint", handoff["handoff"])
                self.assertIn("Staged diff --stat:", handoff["handoff"])
                self.assertIn("Unstaged diff --stat:", handoff["handoff"])

                status, items = _http_json(f"{base}/api/items")
                self.assertEqual(status, 200)
                # Sprint creation already logged 1 open creative item
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["kind"], "creative")
                self.assertEqual(items[0]["title"], "Live Search Sprint")

                status, created = _http_json(
                    f"{base}/api/items",
                    method="POST",
                    payload={"title": "Wire local cockpit", "kind": "creative", "notes": "preserve my note"},
                )
                self.assertEqual(status, 201)
                self.assertEqual(created["status"], "open")
                item_id = created["id"]

                status, metrics = _http_json(f"{base}/api/metrics")
                self.assertEqual(status, 200)
                self.assertEqual(metrics["total_runs"], 1)
                self.assertEqual(metrics["total_tokens"], 250)
                self.assertEqual(metrics["by_role"]["builder"]["total_tokens"], 250)
                self.assertEqual(metrics["open_dev"], 0)
                self.assertEqual(metrics["open_creative"], 2)

                status, promoted = _http_json(f"{base}/api/items/{item_id}/promote", method="POST", payload={})
                self.assertEqual(status, 200)
                self.assertEqual(promoted["kind"], "dev")
                self.assertEqual(promoted["notes"], "preserve my note")
                self.assertEqual(promoted["status"], "open")

                status, metrics = _http_json(f"{base}/api/metrics")
                self.assertEqual(status, 200)
                self.assertEqual(metrics["open_dev"], 1)
                self.assertEqual(metrics["open_creative"], 1)

                with self.assertRaises(HTTPError) as ctx_conflict:
                    _http_json(f"{base}/api/items/{item_id}/promote", method="POST", payload={})
                try:
                    self.assertEqual(ctx_conflict.exception.code, 409)
                finally:
                    ctx_conflict.exception.close()

                status, items = _http_json(f"{base}/api/items")
                self.assertEqual(status, 200)
                self.assertEqual(len(items), 2)
                self.assertEqual(items[0]["title"], "Wire local cockpit")
                self.assertEqual(items[0]["kind"], "dev")
                self.assertEqual(items[0]["notes"], "preserve my note")

                status, done = _http_json(f"{base}/api/items/{item_id}/done", method="POST", payload={})
                self.assertEqual(status, 200)
                self.assertEqual(done["status"], "done")

                status, items = _http_json(f"{base}/api/items")
                self.assertEqual(items[0]["status"], "done")

                with self.assertRaises(HTTPError) as ctx:
                    _http_json(f"{base}/api/items/999/done", method="POST", payload={})
                try:
                    self.assertEqual(ctx.exception.code, 404)
                finally:
                    ctx.exception.close()

                with self.assertRaises(HTTPError) as ctx_prom_missing:
                    _http_json(f"{base}/api/items/999/promote", method="POST", payload={})
                try:
                    self.assertEqual(ctx_prom_missing.exception.code, 404)
                finally:
                    ctx_prom_missing.exception.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


    def test_sanitize_categories_cli_stdin_and_sub_5ms(self) -> None:
        sk_tok = "sk" + "-projTest9988"
        gh_tok = "ghp" + "_alphaBetaGamma123"
        google_tok = "AI" + "zaSyDemoToken777"
        bearer_tok = "Bearer " + "jwtPayload9876"
        sample = (
            f"Tokens: {sk_tok}, {gh_tok}, {google_tok}, {bearer_tok}. "
            "Email: alice.wealth@example.com. "
            "Amounts: $1,250.50, USD 5000, wire $25,000, balance: 12345.67. "
            "Phones: (415) 555-0199 or +1-415-555-0188. "
            "Accounts: SSN 123-45-6789, account #9876543210, 4111-2222-3333-4444. "
            "Wealth: Private Client RSU grant, Centurion card, net worth review. "
            "Safe: port 8765 on 2026-12-07 and check balance."
        )
        # Warmup and <5ms latency check over ~4KB text
        sanitize_text(sample)
        big_sample = "\n".join([sample] * 10)
        t0 = time.perf_counter()
        res = sanitize_text(big_sample)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 5.0, f"sanitize took {elapsed_ms:.2f}ms")

        single = sanitize_text(sample)
        out_text = single["sanitized_text"]
        for placeholder in (
            "[REDACTED_SECRET]",
            "[REDACTED_EMAIL]",
            "[REDACTED_AMOUNT]",
            "[REDACTED_PHONE]",
            "[REDACTED_ACCOUNT]",
            "[REDACTED_WEALTH]",
        ):
            self.assertIn(placeholder, out_text)
        for leak in (sk_tok, gh_tok, google_tok, "jwtPayload9876", "alice.wealth@example.com", "123-45-6789", "9876543210", "415) 555-0199", "$1,250.50"):
            self.assertNotIn(leak, out_text)
        self.assertIn("port 8765 on 2026-12-07", out_text)
        self.assertIn("check balance", out_text)
        self.assertIsInstance(single["categories"], list)
        self.assertEqual(single["categories"], ["secret", "email", "wealth", "amount", "phone", "account"])
        self.assertGreaterEqual(single["redaction_count"], 12)

        # CLI stdin (`-`) with --json and file path without --json
        cli_stdin = _run_cli("sanitize", "-", "--json", input_text=sample)
        self.assertEqual(cli_stdin.returncode, 0, cli_stdin.stderr)
        cli_body = json.loads(cli_stdin.stdout)
        self.assertEqual(cli_body["redaction_count"], single["redaction_count"])
        self.assertEqual(cli_body["categories"], single["categories"])

        # Additional edge cases: high net worth, 8-digit account, api_key/password assignments
        kv_sample = f'{"api_" + "key"}=topsecret {"pass" + "word"}=hunter2 high net worth acct 12345678'
        kv_res = sanitize_text(kv_sample)
        self.assertNotIn("topsecret", kv_res["sanitized_text"])
        self.assertNotIn("hunter2", kv_res["sanitized_text"])
        self.assertNotIn("12345678", kv_res["sanitized_text"])
        self.assertEqual(kv_res["categories"], ["secret", "wealth", "account"])

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fpath = Path(tmp) / "notes.txt"
            fpath.write_text(f"Contact bob@corp.io with {sk_tok}\n", encoding="utf-8")
            cli_file = _run_cli("sanitize", str(fpath))
            self.assertEqual(cli_file.returncode, 0, cli_file.stderr)
            self.assertIn("[REDACTED_EMAIL]", cli_file.stdout)
            self.assertIn("[REDACTED_SECRET]", cli_file.stdout)
            self.assertNotIn("bob@corp.io", cli_file.stdout)

            missing = _run_cli("sanitize", str(Path(tmp) / "missing.txt"))
            self.assertNotEqual(missing.returncode, 0)

    def test_handoff_cli_git_items_memos_and_word_cap(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root_tmp = Path(tmp)
            repo = root_tmp / "kepler-wt"
            repo.mkdir()
            _git_init(repo)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "dev@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Dev"], check=True)
            (repo / "base.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "unstaged.py").write_text("u = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "base.py", "unstaged.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            # Staged + unstaged diffs + 12 status files (verify top-10 cap)
            (repo / "base.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "base.py"], check=True)
            (repo / "unstaged.py").write_text("u = 1\nv = 2\n", encoding="utf-8")
            for i in range(11):
                (repo / f"extra_{i:02d}.txt").write_text(f"{i}\n", encoding="utf-8")

            db_path = root_tmp / "handoff.db"
            env = {"SHADOW_DB_PATH": str(db_path)}
            for i in range(1, 5):
                _run_cli("state", "add", f"Open task {i}", "--kind", "dev", env=env)
            done_res = _run_cli("state", "add", "Finished task", "--kind", "dev", env=env)
            done_id = json.loads(done_res.stdout)["id"]
            _run_cli("state", "done", "--id", str(done_id), env=env)

            for i in range(1, 5):
                _run_cli("memo", "set", f"topic-{i}", f"Memo body number {i} details", env=env)
                time.sleep(0.01)

            res = _run_cli("handoff", "--repo", str(repo), "--max-words", "250", "--json", env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            payload = json.loads(res.stdout)
            text = payload["handoff"]
            self.assertLessEqual(payload["word_count"], 250)
            self.assertEqual(payload["word_count"], len(text.split()))
            self.assertIn("Branch:", text)
            self.assertIn("Worktree: kepler-wt", text)
            self.assertIn("base.py", text)
            self.assertIn("unstaged.py", text)
            # Top-10 status cap
            status_line = next(ln for ln in text.splitlines() if ln.startswith("Status:"))
            self.assertEqual(len(status_line.removeprefix("Status: ").split("; ")), 10)
            # Top-3 open items (4, 3, 2; not 1 or Finished task)
            for keep in ("Open task 4", "Open task 3", "Open task 2"):
                self.assertIn(keep, text)
            self.assertNotIn("Open task 1", text)
            self.assertNotIn("Finished task", text)
            # Latest-3 memos (4, 3, 2; not 1)
            for keep in ("topic-4", "topic-3", "topic-2"):
                self.assertIn(keep, text)
            self.assertNotIn("topic-1", text)

            # Strict lower --max-words cap and plain-text output
            capped = _run_cli("handoff", "--repo", str(repo), "--max-words", "45", env=env)
            self.assertEqual(capped.returncode, 0, capped.stderr)
            self.assertLessEqual(len(capped.stdout.split()), 45)

if __name__ == "__main__":
    unittest.main()
