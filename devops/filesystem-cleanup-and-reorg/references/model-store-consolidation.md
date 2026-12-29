# Model and cache stores on this host

One root: `~/modelos` (~114 GB). Every legacy path below is a symlink into it — deleting a shim
breaks the consumer that still points there, so they stay forever.

| Canonical | Legacy shim (keep) | Consumer |
|---|---|---|
| `~/modelos/lmstudio/gguf` | `~/.lmstudio/models` | LM Studio GUI + `lms` CLI; compose `produccion/llama-sycl`, `produccion/llama-vulkan` (bind `/models:ro`); `~/.config/systemd/user/qwen36-server.service` |
| `~/modelos/lmstudio/staging` | `~/workspace/lms-staging` | `workspace/lmstudio-v100-download-v2.sh` (aria2 partial downloads live here) |
| `~/modelos/openvino/ir` | `~/modelos/.openvino-ir` and `~/produccion/openvino-models/.openvino-ir` | OVMS container `ia-gpu-intel-openvino` (bind `/models`), `~/.local/bin/ovms-model` writes `config.json` here |
| `~/modelos/openvino/npu-cache` | `~/.cache/openvino_npu` | OpenVINO NPU plugin cache |
| `~/modelos/openvino/{ir,embeddings}-storage` | `~/produccion/openvino_{ir,embeddings}_storage` | OpenVINO embedding servers |
| `~/modelos/cache/huggingface` | `~/.cache/huggingface` | `hf` CLI, transformers, llama.cpp conversions |
| `~/modelos/cache/{sentence_transformers,chroma}` | `~/.cache/...` | embeddings + chromadb |
| `/mnt/data/modelos/ninfer` (NVMe DATA repo) | `~/produccion/ninfer-v100/models` | ninfer container `ninfer-serve` (bind `/models`), router `~/produccion/ia-services-stack/ninfer-router.sh` |

Ports and probes that actually answer:

- ninfer: host **:8090** (`ninfer-serve.service`), probe
  `curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8090/v1/models` -> 200 (model id in
  body). After shim/move, relaunch the ROUTER script (not just `docker restart`): the unit is
  `Type=oneshot ... RemainAfterExit`, so restarting the container kills the in-container daemon and
  nothing relaunches it. Prove the shim with `stat -c %i` equality between the path and the NVMe
  file, != the `.orig`.
- OVMS: container publishes 8000/tcp on host **:8006** (`docker port ia-gpu-intel-openvino`), probe
  `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8006/v1/models` -> 200 and lists 3 models.
- LM Studio CLI: `lms ls` must still report the same model count and total GB after a move.
- Bind-mount proof without starting the real stack:
  `docker run --rm -v /home/arkantu/modelos/lmstudio/gguf:/mnt:ro alpine:latest sh -c 'ls /mnt'`.

## Verification set after any move in this tree

```bash
# shims alive (follows links; 10/10 expected)
for l in ~/.lmstudio/models ~/workspace/lms-staging ~/modelos/.openvino-ir \
         ~/.cache/huggingface ~/.cache/sentence_transformers ~/.cache/chroma \
         ~/.cache/openvino_npu ~/produccion/openvino_ir_storage \
         ~/produccion/openvino_embeddings_storage ~/produccion/openvino-models/.openvino-ir; do
  printf '%-52s %s\n' "$l" "$([ -e "$l" ] && echo OK || echo ROTO)"
done
lms ls | head -3
curl -s -o /dev/null -w 'OVMS %{http_code}\n' -m 5 http://127.0.0.1:8006/v1/models
docker exec ia-gpu-intel-openvino ls /models | head -3
(cd ~/produccion/llama-sycl && docker compose config >/dev/null && echo compose-ok)
systemctl --user daemon-reload
ls -lL "$(grep -o '/home/arkantu/[^ ]*\.gguf' ~/.config/systemd/user/qwen36-server.service | head -1)"
# no leftovers
search_files '\.lmstudio/models|lms-staging' path=~/produccion, ~/.config/systemd/user
```

## Notes that cost time

- `du -sh ~/produccion/openvino-models/.openvino-ir/*` prints the target's contents: the path is a
  shim, so the "5,2 G" figure is the same 29 G store counted twice.
- The OVMS container keeps serving through the move: the bind mount holds the inode, and the config it
  reads is at the same inode after `mv`. Never stop it to "refresh" the path; restart only after the
  compose rewrite, and `up -d --force-recreate` if a mount source still shows the old prefix.
- `llama-sycl` / `llama-vulkan` have no container created most of the time (compose-defined only), so
  their path change is verified with `docker compose config` + an ephemeral mount, not by starting an
  8B model on the iGPU.
