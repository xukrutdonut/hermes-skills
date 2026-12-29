# OVMS Model Inventory, Retention, and Pruning

Use this workflow before removing OpenVINO IR models from an OVMS-backed service. It covers registered models, on-disk artifacts, embeddings, and runtime dependencies.

## Procedure

1. Inspect the live deployment before trusting an old inventory. Record container status/restart policy and map the actual host mount for `/models`; locate the mounted config file from that mapping, not from a remembered path. Compare directory names and sizes with `model_config_list` entries. When the service is reachable, capture `GET /v1/config`, `GET /v1/models`, and the readiness endpoint. An on-disk directory is not proof that OVMS serves it, and an old config or service note is not proof that it is still current.

2. Convert the requested retention rule into an explicit list of model IDs/directories before deletion. Classify architecture from model metadata/config rather than names alone. If the request names particular sizes but also says to retain only a broad class (for example, large MoE), resolve whether that means every other chat LLM or only the named sizes when the difference is material; ask rather than expanding destructive scope by inference. Treat embedding/reranking models separately from chat LLMs and preserve them unless the request or dependency audit includes them. Do not delete an unregistered directory merely because it is absent from the registry; verify that it is within the requested retention policy.

3. Check consumers of every candidate ID: deployment/compose environment, preload lists, UI/backend aliases, systemd units, scripts, and other service configs. Preserve models used by active consumers. Review both config IDs and user-facing aliases, since they may differ.

4. Report the exact candidate directories, registered IDs, and reclaimable byte total. Then stop the service cleanly before changing the registry or deleting files; this prevents inference workers from reading files while they disappear. Record its previous running/stopped state and restart policy so the final state can be restored deliberately.

5. Back up the host-side registry and verify the backup. Edit JSON structurally: filter only the approved `model_config_list` entries, retain unrelated top-level settings, validate the resulting JSON, and atomically replace the config file. Delete only the approved, verified child directories under the resolved model root. Reject symlinks or paths outside that root; never use a wildcard deletion or remove a whole storage root. Model-file deletion is not rolled back by restoring the config, so review the exact directory list before executing it.

6. Restart only if the service was running before the change. Verify readiness, confirm each retained model is available in `/v1/config` and listed by `/v1/models`, confirm removed IDs are absent, and check service logs for load failures. Recheck disk usage and report the measured result. If startup fails, restore the backed-up config and diagnose before claiming success; do not claim deleted weights can be recovered from a config backup.

## OVMS-specific checks

- `docker inspect <container>` identifies the actual mount source and container state, including when the service is stopped.
- Read the mounted `config.json` and list its `model_config_list[*].config.name` values; compare these with actual model subdirectories and byte sizes.
- Distinguish registry membership, runtime availability, and directory presence as three separate facts.
- Embedding endpoints may be consumed by retrieval/indexing services even when chat models are being pruned; audit them independently.
- When a request is ambiguous between “remove only these sizes” and “remove all non-retained chat models,” obtain the user's choice before deleting additional model families.
