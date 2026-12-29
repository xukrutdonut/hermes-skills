# Lapilli deploy: working docker-compose + basalt_config v2 (Khazad-dum)

Verified layout in `/home/arkantu/produccion/lapilli-stack/`. The image's own ENTRYPOINT is
`basalt serve`, so plain `docker run ... image <cmd>` runs the server, not your command.

## docker-compose.yml (CDI GPU, no `--gpus`)

Key points that took iterations to get right:
- **Compose has no `cdi_device_requests` key** — GPU via CDI is `deploy.resources.reservations.devices`
  with **both** `driver: cdi` **and** `capabilities: [gpu]` (Compose refuses each without the other).
  `--gpus all` is a `docker run`-only flag, not Compose.
- `BASALT_PEER_NO_P2P=1` keeps Volta P2P copies off (default-safe; re-enabling is on the user).

```yaml
services:
  lapilli:
    image: lapilli-v100:0.8.0
    container_name: lapilli-serve
    restart: unless-stopped
    volumes:
      - ./data:/data
      - /mnt/data/modelos/lapilli-models:/models
    ports:
      - "8080:8080"
    environment:
      - HOME=/data
      - BASALT_PEER_NO_P2P=1
    deploy:
      resources:
        reservations:
          devices:
            - driver: cdi
              capabilities: [gpu]
              device_ids: ["nvidia.com/gpu=all"]
```

Validate with `docker compose config` before `up` — it catches the schema mistakes.

## basalt_config.json (v2)

Server options in `server`, engine-wide flags in `engine`, per-file flags in each `models[]` entry;
paths are relative to the file (`/data` inside the container). The config interpreter lives in
`serve/config.py` — unknown keys raise `ValueError`. For the V100 with expert-offload:

```json
{
  "version": 2,
  "server": { "port": 8080, "host": "0.0.0.0" },
  "engine": { "kv": "int8", "context-size": 32768, "resident-experts": true, "mmap-experts": true },
  "models": [ { "model": "/models/Qwen3.8-FN-UD-IQ3_XXS.basalt", "alias": "Qwen3.8-FN-IQ3_XXS" } ]
}
```

The repo's `convert.py`/`serve/config.py` name the option keys: `gpu`, `kv`, `context-size`,
`resident-experts`, `mmap-experts`, `kv-resident`, `max-context`, reasoning/decode knobs — keep flags
the ones the engine binary actually accepts (a pack won't start against a flag it has no kernel for).

## Health + bench call

Wait on `GET /v1/models` (200) before benching; the OpenAI-compatible endpoint is
`/v1/chat/completions` (streaming SSE). The bench harness that measures decode/prefill/TTFT against
both Lapilli :8080 and ninfer :8090 and writes `results/bench_<ts>.md|.json` is
`/home/arkantu/produccion/lapilli-stack/bench.py`.
