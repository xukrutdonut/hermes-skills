# Symptom: "modelos perdidos / ya no son visibles en oi"

Audited 2026-10-04 against `ia-gpu-intel-openvino` on Khazad-dum. Use when the
user says the Intel (OpenVINO) container "lost models" or models no longer
appear in the `oi` / `oi-menu` list. Complements
[ovms-intel-service-audit.md](ovms-intel-service-audit.md) (liveness audit) and
[oi-menu-multi-backend-routing.md](oi-menu-multi-backend-routing.md) (the menu
script itself).

The container is almost never the culprit. Check these four things before
touching it.

## 1. OVMS serves ONLY what `/models/config.json` declares

The legacy custom image ran `server.py`, which **auto-discovered** every IR
directory under `MODELS_DIR` (`os.listdir(MODELS_DIR)`). After the migration to
`openvino/model_server --config_path /models/config.json`, a model directory
that is not listed in `config.json` is invisible **even though it sits on
disk**. So the migration silently dropped the old set — observed missing:
`qwen2.5-3b-instruct`, `qwen2.5-coder-7b`, `llama-3.2-1b`, `llama-3.2-3b`,
`meta-llama-3.1-8b`, `qwen1.5-moe`, `deepseek-v2-lite-chat`,
`deepseek-coder-v2-lite-instruct` (all still referenced by the repo's
`ia-gpu-intel-openvino/convert_models.py`).

```bash
MODELS=/home/arkantu/modelos/.openvino-ir
ls -1 "$MODELS"                       # dirs actually on disk
cat "$MODELS/config.json"             # models OVMS will serve
curl -s http://localhost:8006/v1/models | grep -o '"id":"[^"]*"'
```

Mount chain: compose mounts
`/home/arkantu/produccion/openvino-models/.openvino-ir:/models`, and that path
is a **symlink** to `/home/arkantu/modelos/.openvino-ir`; Docker resolves the
symlink at container start, so re-check with `readlink -f` after any move.

Beware HF-cache entries that look like the missing models but are **empty
placeholders** (`du -sh` = 12K, no `snapshots/`) — e.g.
`models--OpenVINO--Qwen2.5-Coder-7B-Instruct-int4-ov` and
`models--OpenVINO--FLUX.1-schnell-int4-ov`. Check before promising a local
restore; otherwise it is a fresh download/convert.

## 2. A backend that is DOWN silently drops all of its models

oi/oi-menu merges several backends; a dead one contributes nothing and is
**not** flagged as an error. Host port map (verified 2026-10-04):

| Port | Container | What | Internal |
|------|-----------|------|----------|
| 8006 | `ia-gpu-intel-openvino` | OVMS | 8000 |
| 8007 | `mcp-bridge/oi_mcp_proxy.py` | mirrors OVMS `/v1/models` verbatim | — |
| 1235 | `ia-gpu-amd-rx480` | LM Studio | 1234 |

```bash
for p in 8006 8007 1235; do
  printf '%s -> ' $p; curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://localhost:$p/v1/models
done
```

## 3. OVMS `/v1/models` has no `loaded` field

oi therefore renders every OpenVINO entry as `[OV-OFF]`. Cosmetic, **not** a
fault — the legacy `server.py` did return `loaded`. Real per-model state comes
from `/v1/config` (`state: AVAILABLE`, `error_code: OK`).

## 4. Corrupted container: "Up (unhealthy)" but unreachable

```bash
docker exec <c> true                      # OCI runtime exec failed: ... error executing setns process: exit status 1
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:1235/v1/models   # 000
```

The inner API can still answer its own healthcheck while the published port and
`exec` are dead. Remedy: **recreate** — `docker compose up -d --force-recreate
<svc>`. A plain `restart` reuses the broken namespace. (Symptom diagnosed
in-session; recreate not yet applied, so treat as the presumptive fix.)

## GPU hang → ovms dies → container restarts (looks like models vanished)

`dmesg -T | grep -iE 'i915|GPU HANG'` showing
`GPU HANG: ecode 12:... in ovms` means the OpenCL/Level-Zero context was reset
and the ovms process died (2026-10-04 09:58, `Restarts` went to 1). All models
reload from `ov_cache` in ~2 minutes, so right after a boot the menu is
legitimately short — wait and re-probe before debugging.

```bash
docker inspect ia-gpu-intel-openvino --format \
  'Restarts={{.RestartCount}} Started={{.State.StartedAt}} Finished={{.State.FinishedAt}}'
docker logs --timestamps ia-gpu-intel-openvino | tail -3
```

Pitfalls:
- `docker logs --since <ISO>` can return **0 lines** on a timezone mismatch —
  prefer `--timestamps` + `tail`.
- A hang can abort the process *during* model loading (seen 2026-10-02 ~15:00,
  `[GPU] CL_OUT_OF_RESOURCES`), leaving the log cut mid-`Initializing ...
  servable` with later models never AVAILABLE.
- The stock OVMS image has **no Docker healthcheck** (`Health=n/a` is normal) —
  only `ia-gpu-amd-rx480` carries one.

## Related menu-script quirk

`oi-menu` filters embeddings by substring (`embedding`, `minilm`, `all-`), so
`all-MiniLM-L6-v2-ov` is hidden but **`nomic-embed-text-v1.5-ov` is not** (its
id contains none of those substrings) and shows up as a chat entry. Filter bug,
not model loss.
