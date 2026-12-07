# Shadow Swarm v2.4 — Kepler + Antigravity (`agy`)

Low-token dev & creative partner for **GitKraken Kepler** + **Antigravity (`agy`)**. 100% native local-first: Python 3 stdlib + SQLite WAL.

## Token Discipline
- **Direct-First**: Solve 1–2 file edits and ideation in 1 turn; delegate only to `muse` (divergence) or `builder` (multi-file build+test).
- **Slice Reads**: Run `python3 scripts/swarm_ctl.py context-pack <path> --skeleton` or `grep_search` first; read targeted slices only.
- **Terse Handoffs (`<= 120` words)**: `Goal | Files | Constraints | Done-When`.
- **Model Tiering**: `shadow-partner` on `pro`; `muse` & `builder` on `flash`.

## Native & Worktree Hygiene
- SQLite WAL (`.shadow/state.db`), local files, and `127.0.0.1` (`scripts/shadow_hub.py`) only—no Supabase, Cloudflare, or pip/npm deps.
- Stay inside the active Kepler git worktree; ask before pushes, billing, or destructive ops.
- Run unit tests + `python3 scripts/swarm_ctl.py validate` before done; zero `# TODO` stubs or secrets.
