# NVIDIA host: "the CUDA runtime is not compatible with your GPU"

Three different failures are reported under that headline. Rule them out cheapest-first, and never rewrite drivers or runtimes before step 0 comes back clean.

0. **VRAM contention — by far the most common.** A load that dies with `error loading model: unable to allocate CUDA0 buffer` (log: `ggml_backend_cuda_buffer_type_alloc_buffer: ... cudaMalloc failed: out of memory`) is not a compatibility verdict; another process owns the card. Check `nvidia-smi --query-gpu=memory.total,memory.used,memory.free --format=csv` and `nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv`, stop the holder (another serving stack can pin 30 of 32 GB), and retry: the same `lms load` then succeeds with no app restart. A `cudaMalloc` that fails on a 32 GB card while `nvidia-smi` prints a few hundred MiB used means you are reading a stale sample — always re-read total/used/free together.

When the failure really is the compat gate, the verdict comes from the GPU survey LM Studio runs **at app launch**, not from the runtime's kernels, so a bad survey is cached for the whole session and a restart is part of the fix — never the last resort. Order of work:

1. Prove the kernels before touching the app: run the runtime's own binary directly, bypassing the app.
   ```
   R=~/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-nvidia-cuda-avx2-<ver>
   V=~/.lmstudio/extensions/backends/vendor/llama-cuda-vendor-v1
   cd $R && LD_LIBRARY_PATH=$R:$V ./llama-server -m <tiny.gguf> -ngl 99 -c 256 --port 18081
   ```
   `model loaded` + the process holding VRAM in `nvidia-smi --query-compute-apps=pid,process_name,used_memory` means the backend ships kernels for that card and the app's verdict is the only thing broken. `~/.lmstudio/models` is often empty, so keep a ~19 MB probe GGUF (`ggml-org/models` → `tinyllamas/stories15M-q4_0.gguf`) in the workspace for this.
2. Look for broken CUDA state the survey trips over. The one that bites on a hand-installed driver: **`/dev/nvidia-uvm` missing because `nvidia-modprobe` was never installed**, so NVIDIA's udev rules never create the node. `nvidia-smi` still works (no uvm needed) while any real CUDA init fails, which reads exactly as "no usable GPU". Create the nodes — `scripts/nvidia-uvm-nodes.sh` in `pcie-egpu-diagnostics` does `modprobe nvidia_uvm` + `mknod` off the major in `/proc/devices` — and make it persistent with `modules-load.d/nvidia-uvm.conf` plus a oneshot unit.
3. Restart the app after the environment is sane (`pkill -f '/opt/LM[-]Studio/lm-studio'`, relaunch `/opt/LM-Studio/lm-studio`), because the survey result is not re-run on demand.
4. Volta / sm_70 is supported by these runtimes. The log line `Flash Attention not supported, set to disabled` alongside `layer 0 is assigned to device CUDA0` is the expected FA gate (Turing and up), not an offload failure. Do **not** promote the kernel-arch string scan (`strings libggml-cuda.so | grep -oE 'sm_[0-9]+' | sort -u` → `sm_50 sm_61 sm_75 sm_80`, no `sm_70`) into a "no kernels for this card" conclusion: a V100 still loads and generates with layers on `CUDA0` and the GPU at 97% with that exact binary. The runtime's own load + a real completion is the only admissible evidence; the strings are a hint at best.

### Where the "Non Compatible" badge actually comes from (it is not a gate)

The badge in Settings → Runtime → *Engines & Frameworks* is catalog metadata, not a kernel or survey verdict. Read the same file the app reads: `curl -s https://extensions.lmstudio.ai/master-lists-v2/backends-master-list-stable.json` and inspect `manifest.gpu` per entry. Every CUDA pack (cuda11, cuda12, cuda13; linux and win) declares `targets: ["7.5","8.0","8.9","9.0","10.0","12.0"]`, so a compute-capability **7.0** card (V100/Volta) is outside the declared range and is flagged `Non Compatible` while still loading and generating.

Rules that follow, each verified the hard way:
- Do **not** try to clear the badge by editing the installed `backend-manifest.json` (adding `targets: ["7.0", ...]`) — the verdict is re-read from the catalog on every launch and the badge stays. Revert such edits so a future update does not trip over them.
- Do **not** install the `cuda12`/`cuda13` packs expecting native Volta kernels: their `targets` start at 7.5 as well, and CUDA 13 dropped Volta outright.
- On a V100 the working runtime is the legacy CUDA 11.8 pack `llama.cpp-linux-x86_64-nvidia-cuda-avx2` (the largest of the three, for that reason): its `.target sm_50` PTX is JIT-compiled by the driver for sm_70, so it runs — un-tuned, Flash Attention disabled by design.
- Say plainly that the badge is advisory. Clearing it requires a self-built engine whose manifest declares `targets` including `"7.0"` (needs `nvcc` + `-DCMAKE_CUDA_ARCHITECTURES=70`), not a setting. Toolkit version choice, host-compiler pinning, the llama.cpp commit to match and the pack drop-in point: `references/nvidia-cuda-compat-badge.md` ("Self-build for sm_70").

Catalog structure, per-pack target table and the GUI recipe to read the badge: `references/nvidia-cuda-compat-badge.md`.

