# AMD GPU Cold Reset — Stale renderD Device in Docker Containers

## Session Context

RX 480 (Polaris10, PCI 0001:01:00.0) on rpi5 node .80. LM Studio runs
inside Docker container `lms-amd-node-isolated` with `--device /dev/dri`
passthrough. After a GPU cold reset, inference fell back to CPU (1 tok/s
instead of 6+ tok/s) even though the llama-server process had Vulkan libs
loaded.

## Root Cause

When the amdgpu driver re-probes after a cold reset (or GPU recovery), the
kernel may assign a **new renderD minor number**. In this session:

- Container created when GPU was `renderD129` (minor 129).
- GPU cold reset → host now has `renderD130` (minor 130). `renderD129` no
  longer exists on the host.
- Docker containers with `--device /dev/dri` get **static device files**
  captured at creation time. The container still sees `renderD129` inside
  `/dev/dri/`, but that device node points to a non-existent minor.

## Symptoms

1. `vulkaninfo --summary` → `Failed to detect any valid GPUs in the current
   config` / `vkEnumeratePhysicalDevices failed with ERROR_INITIALIZATION_FAILED`.
2. `dd if=/dev/dri/renderD129 of=/dev/null bs=1 count=1` → `No such device`
   (the device file exists but the kernel has no backing device).
3. `cat /proc/<pid>/maps | grep vulkan` shows `libvulkan_radeon.so` and
   `libggml-vulkan.so` loaded — the process *thinks* it has Vulkan, but
   can't open the actual device.
4. llama-server runs at 236% CPU (pure CPU compute), ~1 tok/s for a 7B
   model. VRAM shows ~4GB used (from the stale mapping) but no real GPU
   activity.

## Diagnosis Steps

```bash
# 1. Compare render nodes: host vs container
# On the host:
ls /sys/class/drm/ | grep render
# → renderD128 renderD130   (renderD129 is GONE)

# Inside the container:
docker exec <container> ls -la /dev/dri/
# → renderD129 still visible (stale!)

# 2. Test device access from inside the container
docker exec <container> dd if=/dev/dri/renderD129 of=/dev/null bs=1 count=1
# → "No such device" = stale device file

# 3. Check which render node the process has open
docker exec <container> bash -c 'ls -la /proc/$(pidof llama-server-real)/fd | grep render'
# → shows renderD129 (stale) instead of renderD130 (current)

# 4. Verify Vulkan can't see the GPU
docker exec <container> vulkaninfo --summary 2>&1 | grep -E 'GPU|ERROR'
# → "Failed to detect any valid GPUs"
```

## Fix

**Recreate the container** so it picks up the current device files:

```bash
# Save the container's config first
docker inspect <container> --format '{{json .HostConfig.Devices}}'
docker inspect <container> --format '{{range .Config.Env}}{{println .}}{{end}}'
docker inspect <container> --format '{{range .Mounts}}{{.Source}}:{{.Destination}}{{println}}{{end}}'

# Stop and remove
docker stop <container> && docker rm <container>

# Recreate with the same parameters (devices will pick up current /dev/dri)
docker run -d \
  --name <container> \
  --restart unless-stopped \
  --network host \
  --device /dev/dri:/dev/dri:rwm \
  --shm-size 64m \
  -e MESA_VK_DEVICE_SELECT=1002:67df! \
  -e GGML_VK_VISIBLE_DEVICES=0 \
  -e DRI_PRIME=1 \
  -e VK_DRIVER_FILES=/usr/share/vulkan/icd.d/radeon_icd.json \
  -e VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.json \
  -v <volumes...> \
  <image> \
  /entrypoint.sh
```

### Why mknod doesn't work

Creating the new device file inside the container with `mknod /dev/dri/renderD130
c 226 130` creates the node, but the **cgroup device controller** only permits
access to minors that existed when the container was created. Accessing the
newly created node returns `Operation not permitted`. There is no way to add
a new device minor to a running container's cgroup allowlist without
recreating it.

## Post-Fix Verification

```bash
# Vulkan should now detect the GPU
docker exec <container> vulkaninfo --summary 2>&1 | grep -A5 GPU0
# → deviceName = AMD Radeon RX 480 Graphics (RADV POLARIS10)

# Process should have the correct render node open
docker exec <container> bash -c 'ls -la /proc/$(pidof llama-server-real)/fd | grep render'
# → renderD130 (matches host)

# Speed test: GPU should deliver 6+ tok/s for a 7B model
time curl -s http://localhost:1234/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"...","messages":[{"role":"user","content":"Write a 100 word story"}],"max_tokens":150}'
# → ~24s for 150 tokens = ~6.3 tok/s (GPU)
# vs ~20s for 20 tokens = ~1 tok/s (CPU fallback)
```

## Vulkan ICD api_version mismatch (secondary issue)

The `radeon_icd.json` had `"api_version": "1.4.318"` but the Vulkan loader
(`libvulkan1`) was only `1.3.275`. This mismatch alone doesn't prevent GPU
detection (the loader negotiates the lower version), but it's cleaner to
align them:

```bash
# Check loader version
dpkg -l | grep libvulkan1
# → 1.3.275.0-1build1

# Align ICD to loader
cat > /usr/share/vulkan/icd.d/radeon_icd.json << 'EOF'
{
    "ICD": {
        "api_version": "1.3.275",
        "library_path": "libvulkan_radeon.so"
    },
    "file_format_version": "1.0.1"
}
EOF
```

## Key Lessons

1. **RenderD numbers are not stable across GPU resets.** Always compare
   host vs container `/dev/dri/` contents when GPU compute silently falls
   back to CPU.
2. **Docker `--device /dev/dri` snapshots device files at creation time.**
   A container that was working can break after a GPU reset without any
   change to the container itself.
3. **`mknod` inside a container cannot bypass cgroup device restrictions.**
   Recreating the container is the only fix.
4. **Speed test is the definitive GPU-vs-CPU check.** Check process CPU%
   (>200% = CPU), tok/s (<2 = CPU, >5 = GPU for 7B on RX480), and whether
   `/proc/<pid>/fd` has the correct renderD node open.