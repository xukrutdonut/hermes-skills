# LM Studio CUDA runtime: catalog targets and the "Non Compatible" badge

Why a Tesla V100 (compute capability 7.0) shows `Non Compatible` next to the CUDA runtime while the
same runtime loads models and generates on the card.

## The data the app uses

```
curl -s https://extensions.lmstudio.ai/master-lists-v2/backends-master-list-stable.json -o bl.json
```

30 entries; keys per entry: `name, version, minLMStudioVersion, sizeBytes, sha256, url, vendorLibs, manifest, displayData`.
The gate lives in `manifest.gpu`:

```json
"gpu": { "make": "Nvidia", "framework": "CUDA",
         "targets": ["7.5","8.0","8.9","9.0","10.0","12.0"],
         "minimum_driver_version": "12040" }
```

Verified table (version 2.71.0):

| pack | targets | min driver | size |
|---|---|---|---|
| `llama.cpp-linux-x86_64-nvidia-cuda-avx2` (CUDA 11.8) | *none declared* | none | 241 MB |
| `llama.cpp-linux-x86_64-nvidia-cuda12-avx2` | 7.5 … 12.0 | 12040 | 154 MB |
| `llama.cpp-linux-x86_64-nvidia-cuda13-avx2` | 7.5 … 12.0 | 13000 | 153 MB |
| `llama.cpp-win-x86_64-nvidia-cuda13-avx2` | 7.5 … 12.0 | 13000 | 149 MB |

No entry lists `7.0`, so Volta is never inside the supported range. The legacy CUDA 11 pack is the
only one that runs there, and it does so through driver JIT of its lowest-arch PTX.

## Kernel evidence (V100, CUDA 11 pack 2.71.0)

```
for a in 50 61 70 75 80; do printf 'sm_%s: %s\n' $a \
  "$(grep -c -a "\.target sm_$a" libggml-cuda.so)"; done
# sm_50: 147  sm_61: 147  sm_70: 0  sm_75: 147  sm_80: 147
```

No sm_70 cubin/PTX, yet layers land on `CUDA0`, the card sits at ~97 % utilisation and holds VRAM
from the process. Conclusion: the driver JITs the compute-50 PTX for sm_70. Functional, not tuned,
and the log line `Flash Attention over K/V rows not supported, set to disabled` is that same gate.

## Reading the badge from the running app

```
# quit the app first, using a bracket-class pattern so your own command line cannot match
pkill -f '/opt/LM[-]Studio/lm-studio'
/opt/LM-Studio/lm-studio --remote-debugging-port=9223 --disable-gpu-compositing   # Popen(start_new_session=True)
curl -s http://127.0.0.1:9223/json/list        # must show type=page, url=...renderer/index.html#/chat
```

Then over the page websocket (`suppress_origin=True`):

1. Dispatch Ctrl+Shift+R on `document` twice with ~1.5 s between (KeyboardEvent with `key:'R'`,
   `keyCode:82`, `ctrlKey`/`shiftKey` true) to open Settings → Runtime.
2. `Runtime.evaluate` of `document.body.innerText.replace(/\\n+/g,' / ')` and slice around the string
   `Engines & Frameworks`. A 0.4.28 build prints, in order: `Runtime Selections / GGUF / CUDA llama.cpp (Linux) /
v2.71.0` then the engine list, where the CUDA row ends in `Non Compatible / Latest version`.
3. Same trick for other panes: Ctrl+Shift+H opens Hardware.

Relay the app's own words; do not paraphrase the badge into "the GPU is unsupported".

## What is not the cause

- VRAM contention — a different failure (`cudaMalloc failed: out of memory` at load, `nvidia-smi` naming the
  holder). Fix by freeing the card, not by touching runtimes.
- The GPU survey — a *successful* survey of the V100 exists in `~/.lmstudio/.internal/internal-engine-index.json`
  (`gpuSurveyResult.result.code: "Success"`, `gpuInfo[0].otherInfo.computeCapability: "7.0"`) at the same time
  as `backendCompatibility: {"status":"compatible"}` for both CUDA engines. Both can be green while the
  catalog badge is red; they are independent verdicts.

## Only real fix for the badge

Build llama.cpp with `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=70` and install it as a custom engine whose
manifest `gpu.targets` includes `"7.0"`. Needs the CUDA toolkit (`nvcc` is not present on a driver-only box).
Until then, state that the runtime works by JIT and the badge is advisory.

## Self-build for sm_70

### Picking the CUDA toolkit — CUDA 13 cannot run Volta

CUDA 13 dropped Volta (sm_70) outright, so every 13.x package is useless here regardless of what the
manifest claims. Check what the distro itself offers before reaching for NVIDIA's repo:

```
apt-cache policy nvidia-cuda-toolkit        # Ubuntu 26.10: candidate 12.4.131
```

On a distro whose NVIDIA repo has moved to 13.x (`developer.download.nvidia.com/compute/cuda/repos/ubuntu2604/
x86_64/` only lists `cuda-toolkit-13-*`), installing from NVIDIA's repo gives you the one version you cannot use;
the distro package (12.4) is the correct source and pulls matching dependencies. `--no-install-recommends` keeps it
to the compiler + libs (~2 GB). Install it in the background: the unpack of `nvidia-cuda-dev` alone takes minutes
and a foreground `apt-get` will be killed by the tool's timeout.

After install, verify `nvcc --version` and remember Debian layout: headers in `/usr/include`, libs in
`/usr/lib/x86_64-linux-gnu`, not `/usr/local/cuda`.

### Host compiler must be older than nvcc allows for

`nvcc` 12.4 refuses a GCC 15 host compiler. Install `gcc-13 g++-13` and pin it for CUDA only, keeping the
system compiler for the C++ parts:

```
-DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13
-DCMAKE_CUDA_FLAGS="-allow-unsupported-compiler"   # g++-13.5 vs nvcc's 13.2 ceiling
```

`-- CUDA host compiler is GNU 13.5.0` in the configure output is the confirmation.

### Match the llama.cpp commit LM Studio ships

The pack's `display-data.json` / release notes name it (`llama.cpp release b12177 (commit 6c01da627)`);
check out that commit so `llama-server` arguments and the HTTP/control surface still line up:

```
git clone --filter=blob:none https://github.com/ggml-org/llama.cpp.git llama.cpp-sm70
cd llama.cpp-sm70 && git checkout 6c01da627
```

### Configure and build

```
cmake -B build-sm70 -DCMAKE_BUILD_TYPE=Release \
  -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=70 \
  -DCMAKE_CUDA_COMPILER=/usr/bin/nvcc -DCMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 \
  -DCMAKE_CUDA_FLAGS="-allow-unsupported-compiler" \
  -DGGML_NATIVE=ON -DGGML_CUDA_FA=ON -DGGML_CUDA_GRAPHS=ON \
  -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_CURL=OFF
cmake --build build-sm70 -j 8 --target llama-server llama-cli llama-bench
```

Configure prints the FlashAttention K-V combinations it compiled — `f16-f16;q4_0-q4_0;q8_0-q8_0;bf16-bf16`
with default options, so `-fa on` plus an f16 KV cache is available on Volta. `BUILD_SHARED_LIBS=OFF` gives a
self-contained `llama-server`, which is what you want for a drop-in swap. Keep `-j` at 8–10 on a 16-thread box:
nvcc per-TU memory plus a busy host is how the build gets OOM-killed.

### Where the binary goes

The pack is driven through `engine-protocol-server-artifacts.json`, which lists every file the app expects and
marks `llama-server` as the single executable (`executable_relative_path`). So the swap point is
`~/.lmstudio/extensions/backends/llama.cpp-linux-x86_64-nvidia-cuda-avx2-<ver>/llama-server` — back the pack up
with `cp -a` first. A static binary ignores the pack's own `lib*.so`; it does still need `libcudart.so.12` on the
runtime path (provided by the toolkit install), and the pack's CUDA 11 vendor dir cannot shadow it (different
SONAME).

Not yet verified end-to-end: whether a vanilla (unpatched) `llama-server` satisfies the app's control port and
any `--lmstudio*` flags. Prove it by loading a model through `lms load` and reading `~/.config/LM-Studio/logs/main.log`
for argument/exit errors before declaring the runtime replaced, and confirm real sm_70 SASS landed with
`cuobjdump -sass build-sm70/bin/llama-server | grep -m1 'arch = sm_70'` rather than trusting the build flags.
