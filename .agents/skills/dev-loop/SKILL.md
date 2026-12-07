---
name: dev-loop
description: Low-token native engineering loop for Kepler tasks, features, refactors, and bug fixes.
---
# Dev Loop

1. **Locate**: Run `python3 scripts/swarm_ctl.py context-pack <path> --skeleton` or `grep_search`; read relevant line slices only.
2. **Plan**: State a 3-line plan (target files, native SQLite/`127.0.0.1` interface, unit test check) before editing.
3. **Build**: Edit directly for 1–2 files, or delegate a `<= 120`-word spec (`Goal | Files | Constraints | Done-When`) to `builder`.
4. **Verify**: Run `python3 -m unittest discover -s tests -v` + `python3 scripts/swarm_ctl.py validate` and report `PASS`/`FAIL` + paths.
