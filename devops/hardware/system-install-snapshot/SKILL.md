---
name: system-install-snapshot
description: "Use when snapshotting a system install for reinstall."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [snapshot, reinstall, manifest, versions, github]
    related_skills: [github-repo-management]
---

# System Install Snapshot

## When to Use

The user asks to snapshot/record the current system installation ("repo con la instalación actual", "por si tuviera que reinstalarlo"), or to check whether pinned components have upstream updates.

Create a git repo capturing the CURRENT installed state of a system (components, versions, models, configs) so it can be reinstalled from scratch, plus an update monitor that compares pinned commits against remote HEADs.

## Procedure

1. **Inventory components with exact pins.** For each installed component: `git rev-parse --short HEAD`, `git log -1 --format=%cs`, `git remote get-url origin`, and the branch. Also capture environment facts (kernel `uname -r`, driver version, GPU). Never record "latest" — record the commit hash you actually run.
2. **Inventory data/assets.** For model or data directories: `du -sh` per subdir and list artifact files with sizes. Record paths exactly as deployed (including config files like router INIs that are part of the install, not just binaries).
3. **Write the repo** with three files minimum:
   - `README.md` — components table (name | origin URL | pinned commit | date), environment line, and numbered reinstall steps in execution order.
   - `modelos.txt` (or `assets.txt`) — full asset inventory with sizes.
   - `check-updates.sh` — the monitor (see below).
4. **Test the monitor before committing.** Run it once; a monitor that was never executed is not verified. Exit code 1 when anything is new/errored, 0 when all at date.
5. **Create and push** with `gh repo create <name> --private --source . --push` (user prefers auto-push without asking). Report the repo URL and what the monitor found on first run.

## Monitor script rules

- One associative array `REPOS[name]="url|branch|pin"`; compare `git ls-remote <url> refs/heads/<branch>` first 7 chars against the pin.
- Empty ls-remote output = ERROR (network/auth), not "at date" — distinguish the two.
- After a NEW finding, fetch and show `git log --oneline <pin>..<remote>` (head ~10) so the user sees what changed, not just that it changed.
- Do not auto-update pins: ask whether to bump them or wait for benchmarking. Pins are the reinstall contract.

## Pitfalls

- `chmod +x` + immediate execution in one command triggers approval prompts; split them or accept the prompt.
- Config files that live outside the component dirs (router INI, deployed build dirs under ~/modelos-local) are part of the install — list them in the reinstall steps or the reinstall will silently differ.
- When reporting monitor results, lead with which components are new and the notable commits, not the raw script output.
