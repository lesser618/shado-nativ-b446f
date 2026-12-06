---
name: dev-loop
description: Low-token native engineering loop for Kepler tasks, refactors, and bug fixes.
---
# Dev Loop
1. **Locate**: Search symbols/paths first (`rg`); read only relevant line slices.
2. **Plan**: State a 3-line plan (files, native storage/interface, test check) before editing.
3. **Build**: Edit directly for 1–2 files, or hand a `<= 120`-word spec to `.kepler/roles/builder.md`.
4. **Verify**: Run targeted tests + `python3 scripts/swarm_ctl.py validate` and report `PASS`/`FAIL` + changed paths.
