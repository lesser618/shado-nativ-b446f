# Shadow Swarm v2.5 — Kepler + Antigravity (`agy`)

Native local-first dev & creative partner for **GitKraken Kepler** + **Antigravity (`agy`)**: Python 3 stdlib + SQLite WAL.

## Token Discipline
- **Direct-First**: Solve 1–2 file edits/ideation in 1 turn; delegate only to `muse` (divergence) or `builder` (build+test).
- **Slice Reads**: Run `swarm_ctl.py context-pack <path> --skeleton` or `grep_search` first; read slices only.
- **Terse Handoffs**: `Goal | Files | Constraints | Done-When` (`<= 120`w); use `swarm_ctl.py handoff` (`<= 250`w) for Kepler sync.
- **Model Tiering**: `shadow-partner` on `pro`; `muse` & `builder` on `flash`.

## Native & Worktree Hygiene
- SQLite WAL (`.shadow/state.db`), local files, and `127.0.0.1` (`scripts/shadow_hub.py`) only—no Supabase, Cloudflare, or pip/npm deps.
- Stay inside the active Kepler git worktree; ask before pushes, billing, or destructive ops.
- Run `sanitize` on sensitive text, unit tests, and `swarm_ctl.py validate` before done; zero `# TODO` stubs or secrets.
