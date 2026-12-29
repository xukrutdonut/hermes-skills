---
name: github-secret-audit
description: Use when auditing or remediating secrets in GitHub repos.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [github, security, secrets, gitleaks, audit, gh]
    category: software-development
    related_skills: [github]
---

# GitHub Secret Audit & Remediation

## When to Use

- Audit one or more GitHub accounts/orgs for hardcoded passwords, tokens or keys.
- Remediate after a leak: remove secrets, purge history, enable protections.
- Decide whether a repo is safe to make public / keep public.

Audit accounts/orgs for hardcoded secrets, produce a classified report, and remediate on request.

Accounts for this user: **xukrutdonut** (personal) + **NeuropediaLAB** (org; admin via keyring token).
Git identities that mark "your commits": `arkantu@gmail.com`, `arkantu@users.noreply.github.com`,
`xukrutdonut`, `dev@neuropedialab.org`. Other authors (dependabot, upstream maintainers) are not the user's.

## Audit

1. **Inventory**: `gh api users/<u>/repos --paginate` + `gh api orgs/<org>/repos --paginate`.
   The listing can silently omit repos — reconcile against local mirrors and fill gaps with
   per-repo `gh api repos/<o>/<r> -q '.fork,.private,.visibility'`. Key everything by owner+name;
   names collide across the two accounts.
2. **Mirror-clone all**: `git -c credential.helper='!gh auth git-credential' clone --mirror`,
   parallel (~4) with a backoff retry loop — network flaps kill naive jobs mid-run.
   An *empty* repo clones "successfully" with 0 objects: validate mirrors with
   `git --git-dir=<g> for-each-ref --count=1` before counting them as scanned; empty repos have
   no history to audit.
3. **Scan**: gitleaks (download the release tarball into a bin dir) +
   `references/gitleaks-custom-rules.toml`; one JSON per repo into `scans/`.
4. **Classify before reporting** (raw hit counts overstate everything):
   - repo bucket: own vs fork × public vs private (metadata from step 1);
   - committer bucket: "your commit" vs upstream — fork hits are usually upstream test
     fixtures → informational only, never "leaks";
   - drop placeholders: `{ENV}`/`${ENV}`/`__ENV__`, `your_*`/`tu_*`, `example.com`,
     `cluster.mongodb.net`, commented-out lines, generic defaults (`pass`, `password`);
   - verify the top hits against the real line (`git show <ref>:<file>`) before reporting —
     commented-out URIs and `{LMSTUDIO_KEY}`-style templates are false positives.
5. **Report**: exec summary + per-repo detail; mask secrets as `prefix…suffix (len=N)`, never
   full values. Copy artifacts out of scratch (24h prune) into the workspace.

## Remediate (on "fix it")

- **Protections first** — safe and reversible:
  `gh api -X PATCH repos/<o>/<r> -f 'security_and_analysis[secret_scanning][status]=enabled' -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'`
  (needs `repo` scope + admin permission). Check `.forks_count`/`.stargazers_count` first:
  0/0 means a force-push disrupts nobody.
- **The protections PATCH can 422 "not available for this repository"**: secret scanning and
  push protection on PRIVATE repos require GitHub Advanced Security; on a plan without GHAS
  the API refuses. Don't retry — state plainly that server-side protection is unavailable and
  offer the local equivalent: a gitleaks pre-commit hook in the repo (`gitleaks protect
  --staged`) so secrets never leave the workstation.
- The mirror clones are your backup; push with `--force-with-lease`, never bare `--force`.
- **1-commit repo**: fix the file → `git commit --amend --no-edit` → force-push; history is
  clean without filter-repo.
- **Multi-commit repo**: fix HEAD (secret → `${ENV_VAR}`), `git rm --cached` tracked `.bak`
  files, add `.env.example`, ensure `.gitignore` covers `.env*`; then `git filter-repo
  --replace-text` with a mapping file generated *programmatically from the gitleaks JSON*
  (never hand-type secrets); filter-repo removes `origin` — re-add it, then `push --force --all`.
- **Verify remotely**: `git fetch && git show origin/<branch>:<file>` shows the placeholder;
  re-run gitleaks on the fixed tree.
- **The agent cannot rotate credentials** — deliver a rotation checklist (where each secret
  lives: Zotero API keys page, Google Cloud credentials, service configs) and warn that after
  the `${ENV}` switch a local `.env` with the new values is required or the service breaks.

## Pitfalls

- `export GH_TOKEN=...` persists across terminal calls and overrides keyring auth → every
  gh/git call 401s with "Bad credentials". Fix: `unset GH_TOKEN GITHUB_TOKEN`; verify with
  `gh auth status`. Never export a placeholder token "just in case".
- Terminal cwd and exports persist across calls: after `cd $DIR`, a relative `subdir/...`
  path double-nests and reads come back empty. Use absolute paths in multi-step scripts.
- Never hand-retype a secret into sed/patch (transcription errors); prefer pattern
  substitution (`s#(KEY=).*#\1...#`) or `read_file` the exact line first. Verify every
  substitution result before committing — a patch with `old_string == new_string` is rejected,
  and a bad sed replacement can reach the remote.
- **Tool I/O mangles secret-looking strings.** `read_file`/`cat` may render a value altered
  (a file holding `admin:*** showed as `admin:*** so a literal search for `pass` never
  matches); the same corruption hits typed patterns, so `sed`/`python .replace()` with a literal
  secret silently no-ops, and a generated script listing words like `password`/`token`/`key`
  comes back with broken syntax. Rules: (1) read true bytes with `od -c` or `python repr()`,
  never trust the rendered line; (2) replace with **regex wildcards** — `(admin:)[^@\s]+(@)`,
  `(SECRET_\w+=)\S+` — so the secret literal is never typed; (3) filter gitleaks findings by
  length/pattern in code instead of hand-listing placeholder words; (4) re-verify with
  `repr()`/`od` after each edit, not the tool's echo.
- Make the whole pipeline idempotent (skip valid mirrors, scan only new repos) and poll network
  connectivity before long background runs; outage-killed jobs should resume cleanly instead of
  restarting from zero.
- **Test shell guards with behaviour tests, not lint.** A `${VAR:?msg}` guard written through the
  tool layer arrived mangled (missing opening quote / `:***` → always exit 0, or exit 2 on every
  branch); YAML lint passed but the guard was dead. Extract the line and run it with the variable
  unset/empty/set, asserting exit 1/1/0 — exit codes are corruption-immune evidence.
- **Add `workflow_dispatch` to deploy workflows.** A force-push rewriting a paths-filtered file may not trigger a run; dispatch gives a controlled end-to-end test of the fixed pipeline.
- **Self-hosted runner hosts need `git`.** Without it `actions/checkout` silently falls back to a REST-API tarball download: runs hang or fail in 'Checkout repo' (10+ min stalled, or minutes of silence then failure). Locate the runner (`pgrep -fa Runner.Listener` over the nodes), check `command -v git` there, and remember the runner's `$HOME` files and mounts (`.env`, gluster paths) are part of the workflow contract — a node reboot can also drop daemons the pipeline needs (e.g. glusterd) and a crash mid-run leaves the job stuck until cancelled.
- **A dispatch run stuck in `Checkout` usually means the runner host died, not the workflow.**
  A self-hosted runner that dies mid-job leaves the job `in_progress` indefinitely: check
  `gh api repos/<o>/<r>/actions/runners` (status/busy) and probe the host before waiting
  longer, then `gh run cancel <id>`. Before dispatching, cross-check the workflow's
  mkdir/volume paths against the yml's real mount paths AND the runner host's filesystem — a
  stale path fails only on the runner's node. If the runner is unreachable, verify the deploy
  step by running the workflow's commands verbatim from a surviving cluster node (identical
  spec → idempotent no-op); never retype them from memory — dropping a positional arg (e.g.
  the stack name) produces a false "workflow is broken" alarm.
- **Shred the remediation stashes and grep live configs, not just `.env`.** Once the purge is
  verified, destroy the replace-text mapping, gitleaks JSON (raw Match fragments), pre-purge mirror
  clones and extracted old trees from /tmp and scratch. Then grep the running servers' configs for
  the exposed values: the live authelia `configuration.yml` on gluster still held literals after the
  repo was sanitized — the rotation checklist must cover those copies too (plus `.bak` files).
