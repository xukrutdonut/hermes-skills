---
name: huggingface-hub
description: "HuggingFace hf CLI: search/download/upload models, datasets."
version: 1.0.1
author: Hugging Face
license: MIT
tags: [huggingface, hf, models, datasets, hub, mlops]
platforms: [linux, macos, windows]
---

# Hugging Face CLI (`hf`) Reference Guide

The `hf` command is the modern command-line interface for interacting with the Hugging Face Hub, providing tools to manage repositories, models, datasets, and Spaces.

> **IMPORTANT:** The `hf` command replaces the now deprecated `huggingface-cli` command.

## Quick Start
*   **Installation:** `curl -LsSf https://hf.co/cli/install.sh | bash -s`
*   **Help:** Use `hf --help` to view all available functions and real-world examples.
*   **Authentication:** Recommended via `HF_TOKEN` environment variable or the `--token` flag.

---

## Core Commands

### General Operations
*   `hf download REPO_ID`: Download files from the Hub.
*   `hf upload REPO_ID`: Upload files/folders (recommended for single-commit; also handles resumable uploads of large directories).
*   `hf upload-large-folder REPO_ID LOCAL_PATH`: **[Deprecated]** — use `hf upload` instead.
*   `hf sync`: Sync files between a local directory and a bucket.
*   `hf env` / `hf version`: View environment and version details.

### Authentication (`hf auth`)
*   `login` / `logout`: Manage sessions using tokens from [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
*   `list` / `switch`: Manage and toggle between multiple stored access tokens.
*   `whoami`: Identify the currently logged-in account.

### Repository Management (`hf repos`)
*   `create` / `delete`: Create or permanently remove repositories.
*   `duplicate`: Clone a model, dataset, or Space to a new ID.
*   `move`: Transfer a repository between namespaces.
*   `branch` / `tag`: Manage Git-like references.
*   `delete-files`: Remove specific files using patterns.

---

## Specialized Hub Interactions

### Datasets & Models
*   **Datasets:** `hf datasets list`, `info`, and `parquet` (list parquet URLs).
*   **SQL Queries:** `hf datasets sql SQL` — Execute raw SQL via DuckDB against dataset parquet URLs.
*   **Models:** `hf models list` and `info`.
*   **Papers:** `hf papers ls` — View daily papers.

### Discussions & Pull Requests (`hf discussions`)
*   Manage the lifecycle of Hub contributions: `list`, `create`, `info`, `comment`, `close`, `reopen`, and `rename`.
*   `diff`: View changes in a PR.
*   `merge`: Finalize pull requests.

### Infrastructure & Compute
*   **Endpoints:** Deploy and manage Inference Endpoints (`deploy`, `pause`, `resume`, `scale-to-zero`, `catalog`).
*   **Jobs:** Run compute tasks on HF infrastructure. Includes `hf jobs uv` for running Python scripts with inline dependencies and `stats` for resource monitoring.
*   **Spaces:** Manage interactive apps. Includes `dev-mode` and `hot-reload` for Python files without full restarts.

### Storage & Automation
*   **Buckets:** Full S3-like bucket management (`create`, `cp`, `mv`, `rm`, `sync`).
*   **Cache:** Manage local storage with `list`, `prune` (remove detached revisions), and `verify` (checksum checks).
*   **Webhooks:** Automate workflows by managing Hub webhooks (`create`, `watch`, `enable`/`disable`).
*   **Collections:** Organize Hub items into collections (`add-item`, `update`, `list`).

---

## Download pitfalls (large model repos)

*   **`--include` matches the EXACT filename, case-sensitively, and a miss is silent.** If the glob does not
    match (e.g. repo has `...-NFVP4-Abliterated-ninfer-v3.ninfer` and you pass `...-NInfer-v3.ninfer`), the
    command still exits 0 having downloaded only the files that DID match (usually `README.md`, `SHA256SUMS`,
    `*.conversion.json`). Always `stat`/`ls -l` the file you actually wanted after the run; never trust the
    exit code. To fetch one big artifact, either copy the filename verbatim from
    `https://huggingface.co/api/models/<repo>?blobs=true` (per-file `size`, useful for progress/ETA), or skip
    the CLI and point `aria2c -x8 -s8 --continue` at the `/resolve/main/<file>` URL — it is resumable and
    reports real progress.
*   **Reading progress of a multi-connection download: use the client's own line, not `du`.** With
    `--file-allocation=none` aria2 pre-sizes the file sparse, so `du --apparent-size` shows the full size
    immediately and `du` only allocated blocks. The truth is the `[#gid 13GiB/21GiB(59%) CN:8 DL:12MiB ETA:…]`
    line in its log/console.
*   **401 from `/api/models/<repo>` AND from the repo web page means private/gated, not "does not exist".**
    Without a token (`hf auth whoami` → "Not logged in" — a `HF_TOKEN` env var is not set by default here) the
    only path is a public mirror; look for one before promising the artifact. A gated repo is also a reason to
    prefer a quantized sibling published under a different tag.
*   **Verify against the repo's `SHA256SUMS`, not the API-reported size.** `raw/main/SHA256SUMS` gives the
    authoritative hash; when its size and the API's `size` disagree, the CDN/`Content-Length` is the real one.

---

## Advanced Usage & Tips

### Global Flags
*   `--format json`: Produces machine-readable output for automation.
*   `-q` / `--quiet`: Limits output to IDs only.

### Extensions & Skills
*   **Extensions:** Extend CLI functionality via GitHub repositories using `hf extensions install REPO_ID`.
*   **Skills:** Manage AI assistant skills with `hf skills add`.
