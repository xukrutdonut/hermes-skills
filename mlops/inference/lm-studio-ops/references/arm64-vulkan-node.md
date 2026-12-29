# arm64 node with a discrete AMD GPU (llama.cpp Vulkan)

For hosts where LM Studio cannot offload (arm64: CPU/CUDA-Jetson engines only) and the node must still expose an OpenAI-compatible endpoint on the GPU.

## 1. Confirm the dead end cheaply

```
grep -o '"linux-arm64[^"]*"' ~/.lmstudio/.internal/internal-engine-index.json
```

Only the CPU engine and a Jetson CUDA build appear. Stop there: driver/firmware work cannot add a backend. Keep the LM Studio image (optionally retagged) but serve with llama.cpp.

## 2. Build the server target natively on the host

A configured `~/llama.cpp/build` may lack the server binary even when other targets are built:

```
cmake --build ~/llama.cpp/build --target llama-server -j4
~/llama.cpp/build/bin/llama-server --version
```

Build on the same distro/glibc the container will use, or plan for the compat crutch in step 3. The static build is the real answer — it links only libc/libstdc++/libgomp/libvulkan, so the same binary runs in any trixie-era container with nothing mounted from the host:

```
cmake -S ~/llama.cpp -B ~/llama.cpp/build-static -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF -DGGML_VULKAN=ON -DLLAMA_OPENSSL=OFF -DLLAMA_CURL=OFF \
  -DLLAMA_BUILD_SERVER=ON -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DGGML_NATIVE=ON
cmake --build ~/llama.cpp/build-static --target llama-server -j4
ldd ~/llama.cpp/build-static/bin/llama-server   # only libc/libstdc++/libgomp/libvulkan, no libssl, no curl
```

Full build on a Pi 5 (4 cores) takes ~10 min. `LLAMA_OPENSSL=OFF` is what kills the OpenSSL 3.4 mismatch at the root — verify with `ldd`, not by assumption.

## 3. Run it in a container

Preferred: the node gets its **own minimal image** (~530 MB) — `debian:trixie-slim` + `mesa-vulkan-drivers` + `libvulkan1` + `libgomp1` + the static binary. Copy `templates/llama-server-vulkan.Dockerfile` into a build dir next to the binary, `docker build -t <node>:vulkan-arm64 .`, then run with only two mounts:

```
docker run -d --name <node> --restart unless-stopped --network host \
  -v /dev/dri:/dev/dri --device-cgroup-rule="c 226:* rmw" \
  -v /home/<user>/modelos:/models:ro \
  <node>:vulkan-arm64 --alias <model-id>
```

Confirm no host library leaks in: `docker inspect -f "{{range .Mounts}}{{.Source}}->{{.Destination}} {{end}}" <node>` must show only `/dev/dri` and the models dir. Retag `:latest` to this GPU image and keep the LM Studio image under its own tag (`docker tag`), so `docker save`/rollback stays possible.

Fallback when only a pre-existing image is usable (no build possible yet):

```
docker run -d --name <node> --restart unless-stopped --network host \
  --entrypoint /opt/llama.cpp/build/bin/llama-server \
  -v /dev/dri:/dev/dri --device-cgroup-rule="c 226:* rmw" \
  -v /home/<user>/modelos:/models:ro \
  -v /home/<user>/llama.cpp:/opt/llama.cpp:ro \
  -v /lib/aarch64-linux-gnu/libssl.so.3:/opt/compat/libssl.so.3:ro \
  -v /lib/aarch64-linux-gnu/libcrypto.so.3:/opt/compat/libcrypto.so.3:ro \
  -e LD_LIBRARY_PATH=/opt/llama.cpp/build/bin:/opt/compat \
  -e MESA_VK_DEVICE_SELECT=1002:67df! -e GGML_VK_VISIBLE_DEVICES=0 \
  <image> -m /models/<owner>/<repo>-GGUF/<file>.gguf \
    --host 0.0.0.0 --port 1234 -ngl 99 -fa on --jinja \
    -c 8192 --alias <model-id> -t 4 --metrics
```

Rules that each cost a debugging round:

- **`docker run` args replace the image `CMD`; they never merge with it.** Flags left only in the Dockerfile silently vanish — a current llama-server build then listens on `127.0.0.1:9931` (log line `listening on http://127.0.0.1:9931`) with `n_ctx_slot` equal to the model's trained context instead of your `-c`. Pass `--host 0.0.0.0 --port 1234 -ngl 99 -fa on --jinja -c 8192 -t 4 --metrics` explicitly in every `docker run` (keep a start script as the single source of truth) and read the listening port out of `docker logs` before testing the API.
- **Always pass `--entrypoint`.** Images built for LM Studio carry a shell `CMD` (`["/bin/sh","-c",...]`); appending the binary as args can leave the container running the image's own command. Confirm with `docker top <node>` that the PID line is `llama-server`. The same trap bites the other way when you want a throwaway tool/build container from a serving image: `docker run -d <image> sleep infinity` exits immediately because the image's entrypoint (`/opt/llama-server`) gets those args and rejects them — always `--entrypoint sleep ... infinity` (or `--entrypoint bash`) for utility containers.
- **glibc vs OpenSSL:** a binary built on Debian 13 (glibc 2.41, OpenSSL 3.4) starts in Ubuntu 24.04 (glibc 2.39) and fails only on OpenSSL symbols. Bind-mount the host `libssl.so.3`/`libcrypto.so.3` into `/opt/compat` and put it after the build dir in `LD_LIBRARY_PATH`. A static link removes the crutch permanently.
- **Vendor selection:** `MESA_VK_DEVICE_SELECT=<pciid>!` pins the ICD device; `GGML_VK_VISIBLE_DEVICES=0` then maps it to llama.cpp's index 0. Also add `VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.json` when the image ships several ICDs.
- **Model layout:** publish the GGUF as `/models/<org>/<repo>-GGUF/<file>.gguf`; `--alias` fixes the id clients see, so renames never break clients.

## 4. Verify offload with hardware counters, not logs

This llama.cpp build prints no `ggml_vulkan` lines, so silence in `docker logs` proves nothing. Use:

- `llama-bench -m <gguf> -p 64 -n 16 -r 2 -ngl 0` vs `-ngl 99` — expect an order-of-magnitude jump (measured on RX 480 + Pi 5: pp 9.9 → 232 t/s, tg 3.6 → 42.8 t/s).
- During a long generation: `cat /sys/class/drm/card*/device/gpu_busy_percent` (near 100) and `mem_info_vram_used` (gigabytes, not MB) — this is the only proof the weights are in VRAM.
- `mem_info_vram_used` is **card-wide**: it sums every process holding the GPU. Compare VRAM only with all other servers stopped — a second `llama-server` (another container, an older node container still on its port) doubles the number and makes two CPU/GPU runs look like "offload doubled". `gpu_busy_percent` at ~100 for the duration of a generation, plus the tok/s from the same call, is the claim that survives that confusion.
- Timing one `/v1/chat/completions` call (`completion_tokens / elapsed`) reproduces the GPU number end to end; a CPU fallback lands at single-digit tok/s.
- Curl `/v1/models` from a different machine to prove the node is reachable on the LAN, not just from localhost.

## 4b. Retire LM Studio: run the static server as a host systemd unit

Once the static Vulkan build is proven, the container (and `llmster`) is dead weight: a host unit boots with the node, needs no registry/image, and loses nothing. Order matters — prove the host path before deleting the container.

1. Preflight on the **host**: `LD_LIBRARY_PATH=<engine-dir> ./<engine-dir>/llama-server --list-devices` must print the discrete card (`Vulkan0: AMD ... (RADV ...)`). If the host lacks `libvulkan1`/`mesa-vulkan-drivers`, install them first, or the container remains the only working path.
2. Install `templates/llama-server-vulkan.service` as `/etc/systemd/system/<name>.service` (user in `video`/`render`, `LD_LIBRARY_PATH` = engine dir, `GGML_VK_VISIBLE_DEVICES=0` because arm nodes also enumerate V3D), then `systemctl daemon-reload && systemctl enable --now <name>`.
3. `docker rm -f` the serving container **and every earlier attempt** — builder containers, throwaway test servers, and any older node container still bound to its own API port. They are silently running full model copies that compete for RAM/VRAM and make benchmarks unreadable; `docker ps` right after the switch is part of the verification.
4. Verify from another machine (`curl http://<node>:<port>/v1/models` plus one `/v1/chat/completions` with timings), then `systemctl is-enabled` and `systemctl show -p NRestarts --value` (0 after a clean start).
5. Keep the old image tags until the user decides; deleting images is their call, not part of the migration.

Log notes: llama-server writes relative timestamps (`0.00.451.142`), so the log has no wall clock — correlate with journal/`systemctl status` if needed. `common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 999, abort` is a harmless warning from the auto-fit stage, not a load failure.

Sanity numbers for a 4B Q4 + 8192 ctx on an 8 GB card: ~3.8 GB VRAM (weights ~2.5 GB + KV ~1.2 GB), ~40 tok/s generation, ~110–160 tok/s prefill. A "CPU-speed" 5 tok/s or VRAM near zero means the unit is not offloading — check the env vars, not the flags.

## 5. Repaired Docker image store (verified)

Symptoms: `docker build` fails with `unable to prepare extraction snapshot: AlreadyExists` or missing blobs, and survives `systemctl restart docker`. This is containerd state corruption, not a Docker bug — a fresh containerd root fixes it, and the images can be saved and reloaded around it:

1. `docker save <img> -o /path/on/data-disk/<img>.tar` (works even when `build` is broken — verify the tar size before continuing).
2. `docker rm -f` any local container you own, then `systemctl stop docker.socket docker containerd`.
3. Move the *contents* into a backup dir on the same filesystem — never `mv` the directory itself: `/var/lib/containerd` is often its own mount (`mount | grep containerd`), and moving the mountpoint empties nothing. `mkdir -p /mnt/<data>/containerd-bak-$(date +%F-%H%M); shopt -s dotglob; mv /var/lib/containerd/* /mnt/<data>/containerd-bak-*/`.
4. `systemctl start containerd`, then `systemctl start docker`; `docker info` should report `Images: 0` and the same storage driver.
5. Prove the fix with `docker pull debian:trixie-slim` (this is the command that used to fail), then `docker load -i` the tar and re-run the node.

Checks before wiping: `docker ps -a` must show nothing you did not start, and on a swarm worker the membership state lives in the data-root (`/var/lib/docker/swarm`), untouched by this reset. Reclaim the tar once the image is loaded; keep the backup dir until the node has run for a day.

## 6. Headless `llmster` (LM Studio CLI/engine) without the GUI

The installer is `curl -sL https://lmstudio.ai/install.sh`; read it before running it, because it pins the version and artifact name. Artifacts are `https://llmster.lmstudio.ai/download/<version>-linux-<arch>[.<variant>].tar.gz`, `<version>` like `0.0.25-1` and `<variant>` `.full` for the bundle that already carries the runtimes (order of 1 GB). `HEAD` on those URLs answers 405 — probe with a range GET instead:

```
curl -sL -r 0-1023 -o /dev/null -w "%{http_code}\n" "https://llmster.lmstudio.ai/download/<ver>-linux-arm64.full.tar.gz"
```

Layout: `~/.lmstudio/bin/lms`, `~/.lmstudio/llmster/<ver>/llmster`, plus `extensions/`, `models/`, `hub/`, `server-logs/` and credentials — one directory is the whole footprint (5–6 GB with models).

- `llmster` daemonizes itself: PPID 1, no systemd unit, no cron, no autostart. Stop it with `pkill -x llmster` plus its leftover `llama-server` children; uninstall is that plus `rm -rf ~/.lmstudio`. Back up `settings.json`, `mcp.json`, `credentials/` and `.internal/lm-link-*.json` first — those are the only pieces that cannot be regenerated.
- A GGUF placed under `~/.lmstudio/models/` must be a **hardlink** to the real copy outside, so wiping `~/.lmstudio` never loses the weights; `stat -c %h <gguf>` proves the link count.
- Trial it beside a working node, never on top of it: a second container from the same image, its own `~/.lmstudio` volume, API on a free port (a live server owns 1234 → 1235), and read the actual listening port from the process args/log before claiming it works.

### Do not graft a Vulkan backend into the arm64 engine

Symptoms of the attempt: `libggml-vulkan.so` copied into `extensions/backends/llama.cpp-linux-arm64-<ver>/`, `--list-devices` lists `Vulkan0: AMD Radeon ... (RADV ...)` (it scans the directory), yet a real load logs `warning: no usable GPU found, --gpu-layers option will be ignored` and VRAM stays flat. Cause: `libggml_llamacpp.so` statically registers only `libggml-cpu.so`; `GGML_BACKEND_PATH` pointing at a directory → `Is a directory`, at a `.so` → ignored. There is no plugin slot for it.

Working route: build a **static** `llama-server` (`BUILD_SHARED_LIBS=OFF`, `GGML_VULKAN=ON`, `LLAMA_CURL=OFF`) at the commit the runtime declares in its `display-data.json` (`llama.cpp release b11026` → `git checkout b11026`; the short hash is not a public ref) and drop it in place of the runtime's own binary, so the engine's flags still parse (`--n-gpu-layers 999999 --main-gpu 0 --ctx-checkpoints --kv-unified --load-mode mmap+mlock`). Then prove offload with `gpu_busy_percent`/`mem_info_vram_used`, never with log silence — a CPU-only build also exits 0 with `-ngl 100` and prints nothing about Vulkan.

### Build in a matched container

Build against the same distro/glibc the target image uses, in a container made from that image so nothing has to be bind-mounted:

```
docker run -d --name lms-builder --network host --entrypoint sleep \
  -v $HOME/vkbuild:/build <image> infinity
docker exec lms-builder bash -c "apt-get update -qq && DEBIAN_FRONTEND=noninteractive \
  apt-get install -y -qq build-essential cmake git libvulkan-dev glslc"
docker exec -d lms-builder bash -c "cd /build && git clone --depth 1 --branch <tag> \
  https://github.com/ggml-org/llama.cpp src && cmake -S src -B b -DGGML_VULKAN=ON \
  -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_SERVER=ON \
  -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_CURL=OFF \
  && cmake --build b -j3 --target llama-server >> /build/build.log 2>&1 && echo BUILD_OK >> /build/build.log"
```

`docker exec -d` survives the SSH session ending (the log on the mounted host dir is the progress record); `-j3` on 4 cores leaves headroom for the live server. Remote probing lesson that cost rounds: write multi-line diagnostics to a file on the target and read it back — long nested-quote one-liners with `{{range}}`/`$var` can come back as a single unusable line.
