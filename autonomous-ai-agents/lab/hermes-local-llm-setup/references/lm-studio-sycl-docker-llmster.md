# Dockerized LM Studio (llmster) with IPEX/SYCL Backend

How to make the IPEX/SYCL backend work inside a Docker container running
LM Studio's llmster daemon (not the desktop app). Four separate bugs must
be patched, all via the container's entrypoint.sh so they persist across
restarts.

Learned from a real session with Intel Arc iGPU (Arrow Lake 0x7d51, 87GB
shared memory) in a Docker container with OneAPI bind-mounted from host.

## Architecture

```
Docker container (lms-intel-arc-node-isolated)
  ├── entrypoint.sh          ← applies all 4 patches after llmster starts
  ├── /opt/intel/oneapi/     ← bind-mounted from host
  ├── /dev/dri/renderD128    ← Intel GPU device
  └── llmster daemon
       ├── /root/.lmstudio/extensions/backends/
       │   └── llama.cpp-linux-x86_64-ipex-intelarc-1.0.0/
       │       ├── llama-server          ← wrapper bash script
       │       ├── llama-server.real     ← original ELF binary
       │       ├── backend-manifest.json ← patched (no gpu field)
       │       └── libggml-sycl.so.0     ← needs symlinks restored
       └── /root/.lmstudio/llmster/0.0.21-2/.bundle/
           └── ...same backend...        ← llmster copies here on startup
```

## The Four Patches

### Patch 1: Manifest — remove `gpu` field

llmster only accepts `ROCm | Metal | Vulkan | DirectML | CUDA` as
`gpu.framework`. `"SYCL"` causes:
```
Invalid engine manifest: "received": "SYCL", "message": "Invalid enum value..."
```

Setting it to `"Vulkan"` makes llmster pass Vulkan env vars (wrong).
**Solution**: remove the entire `gpu` field from `backend-manifest.json`:

```bash
IPEX_DST="/root/.lmstudio/llmster/0.0.21-2/.bundle/bin/extensions/backends/llama.cpp-linux-x86_64-ipex-intelarc-1.0.0"
if grep -q '"gpu"' "$IPEX_DST/backend-manifest.json"; then
    sed -i '/"gpu"/,/}/d' "$IPEX_DST/backend-manifest.json"
fi
# Also patch the source copy in extensions/
```

### Patch 2: Restore symlinks after llmster starts

llmster rebuilds its bundle on startup, overwriting the backend directory
and dropping `.so` symlinks. Without them, `libggml-sycl.so.0` can't link.

Must be done AFTER `llmster` starts (sleep 5), not before:

```bash
cd "$IPEX_DST"
ln -sf libggml-base.so.0 libggml-base.so
ln -sf libggml-cpu.so.0 libggml-cpu.so
ln -sf libggml-sycl.so.0 libggml-sycl.so
ln -sf libggml.so.0 libggml.so
ln -sf libllama-common.so.0.1.0 libllama-common.so.0
ln -sf libllama-common.so.0 libllama-common.so
ln -sf libllama.so.0 libllama.so
ln -sf libmtmd.so.0 libmtmd.so
```

### Patch 3: LD_LIBRARY_PATH

The IPEX backend directory must be in `LD_LIBRARY_PATH` so
`liblmstudio_bindings.node` can find `libggml-sycl.so.0`:

```bash
export LD_LIBRARY_PATH="$IPEX_BUNDLE_DIR:${LD_LIBRARY_PATH}"
```

Set this in entrypoint.sh before launching llmster, AND in the wrapper
script (since the wrapper execs llama-server.real in a new shell).

### Patch 4: Wrapper — filter `--flash-attn off` (SIGSEGV)

llmster passes `--flash-attn off` to llama-server. The IPEX/SYCL backend
crashes with SIGSEGV when this flag is present. The fix is a bash wrapper
that filters it out before calling the real binary:

```bash
# Rename the ELF binary
mv llama-server llama-server.real

# Create wrapper
cat > llama-server << 'WRAPEOF'
#!/bin/bash
DIR="$(cd "$(dirname "$0")" && pwd)"
export LD_LIBRARY_PATH="$DIR:$LD_LIBRARY_PATH"

ARGS=()
SKIP_NEXT=""
for arg in "$@"; do
    if [ -n "$SKIP_NEXT" ]; then
        unset SKIP_NEXT
        continue
    fi
    case "$arg" in
        --flash-attn)
            SKIP_NEXT=1   # skip the "off" value too
            ;;
        --mlock|--no-direct-io)
            ;;              # drop these silently
        *)
            ARGS+=("$arg")
            ;;
    esac
done

exec "$DIR/llama-server.real" "${ARGS[@]}"
WRAPEOF
chmod +x llama-server
```

**Must be installed in BOTH paths**:
- `/root/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-ipex-intelarc-1.0.0/`
- `/root/.lmstudio/llmster/0.0.21-2/.bundle/bin/extensions/backends/llama.cpp-linux-x86_64-ipex-intelarc-1.0.0/`

llmster launches `llama-server.real` directly from the bundle path, but
the extensions path is used as a source for bundle reconstruction.

**Idempotency**: The entrypoint function checks if a wrapper is already
installed (`.real` exists AND `llama-server` starts with `#!`). If so, it
skips reinstallation. But `docker restart` triggers bundle reconstruction
which may overwrite the wrapper — the entrypoint must always re-check.

## Entrypoint Order of Operations

```bash
# 1. Set SYCL env vars
export ONEAPI_DEVICE_SELECTOR="level_zero:gpu"
export ZES_ENABLE_SYSMAN=1
export SYCL_DEVICE_FILTER="level_zero:gpu:0"

# 2. Source OneAPI
source /opt/intel/oneapi/setvars.sh --force

# 3. Set LD_LIBRARY_PATH
export LD_LIBRARY_PATH="$IPEX_BUNDLE_DIR:${LD_LIBRARY_PATH}"

# 4. Verify GPU via sycl-ls
sycl-ls | grep "level_zero:gpu"

# 5. Start llmster daemon (background)
"$LLMSTER_BIN" > /tmp/llmster.log 2>&1 &
sleep 5

# 6. Restore symlinks (AFTER llmster starts)
# 7. Patch manifest (remove gpu field)
# 8. Install wrapper (both paths)

# 9. Start HTTP server
lms server start --bind 0.0.0.0 --port 5678

# 10. Enable LMLink
lms link set-device-name "Khazad-dum-Intel-ARC"
lms link enable

# 11. Keep container alive
tail -f /dev/null
```

## Selecting the Backend

```bash
# Inside the container
lms runtime ls                    # list available backends
lms runtime select llama.cpp-linux-x86_64-ipex-intelarc@1.0.0
```

The selection persists in llmster's internal state. After restart, the
entrypoint's manifest patch ensures the backend remains visible.

## Loading Models

```bash
lms load --gpu max -c 8192 -y ministral-8b-instruct-2410
```

- `--gpu max`: full GPU offload (--n-gpu-layers 999999)
- `-c 8192`: context size. 32K loads fine but may crash on large prompts (see below)

## Known Unresolved: SIGSEGV on Large Prompt Prefill

The IPEX/SYCL backend crashes with SIGSEGV during prefill of prompts
larger than ~766 tokens (with default batch sizes). Reducing
`--ubatch-size` from 512 to 256 extends the limit to ~766 tokens, but
prompts of ~1500+ tokens still crash.

**Root cause**: Likely a buffer size limit in the Level-Zero compute
dispatch for large prefill batches on Intel iGPU.

**What does NOT help**:
- Filtering `--mlock` and `--no-direct-io` (no effect on prefill crash)
- Filtering `--kv-offload` and `--kv-unified` (breaks context allocation)
- Reducing `--ubatch-size` to 128 (makes it worse, not better)
- Reducing `--threads` from 6 to 3 (no effect)

**What partially helps**:
- `--batch-size 512 --ubatch-size 256` raises the limit from ~390 to ~766
  tokens before crash

**Practical implication**: The IPEX/SYCL backend works for short prompts
and tool calling, but cannot handle Hermes's ~22K token system prompt. Use
cloud models for Hermes main/delegation, or use the Vulkan backend (which
doesn't have this bug) for large prompts.

## llmster Args (Full List)

These are the arguments llmster passes to llama-server (captured via
wrapper logging):

```
--model <path> --host 127.0.0.1 --port <random> --api-key <random>
--verbosity 3 --no-webui --jinja
--chat-template-file /tmp/lmstudio-llama-chat-template-XXX/chat-template.jinja
--ctx-size 8192 --n-gpu-layers 999999 --n-cpu-moe 0
--main-gpu 0 --tensor-split 0 --split-mode layer
--ctx-checkpoints 32 --batch-size 2048 --ubatch-size 512
--threads 6 --parallel 4
--cache-type-k f16 --cache-type-v f16
--flash-attn off --kv-offload --kv-unified
--no-direct-io --mlock
```

Of these, `--flash-attn off` causes SIGSEGV (must filter). `--mlock` and
`--no-direct-io` may contribute to mmap issues (filter as precaution).
All others are safe for SYCL.