# Shadow Swarm v2 — Kepler Native Edition

Lean, low-token **development and creative partner** built for **GitKraken Kepler** (Chat or Terminal mode, any connected CLI/ACP agent) with **100% native local execution** (SQLite + local filesystem + `127.0.0.1` HTTP; zero cloud BaaS/edge dependencies).

## Quick Start in Kepler
1. Drop `AGENTS.md`, `.kepler/`, `skills/`, and `scripts/` into your repo root.
2. Open the repo in **GitKraken Kepler** (`Settings -> Agents` with Claude Code, Codex, OpenCode, Copilot, Pi, or any ACP agent—Kepler automatically picks up `AGENTS.md` in your task worktree).
3. Validate token budgets and native-only hygiene:
   ```bash
   python3 scripts/swarm_ctl.py validate
   python3 scripts/swarm_ctl.py budget
   ```
4. Initialize local SQLite state (`.shadow/state.db`) or pack minimal file context:
   ```bash
   python3 scripts/swarm_ctl.py state init
   python3 scripts/swarm_ctl.py state add "Prototype Context Firewall" --kind dev
   python3 scripts/swarm_ctl.py context-pack path/to/file.py --max-lines 80
   ```
