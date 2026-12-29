# LMS AMD RX480 Container Recovery (No GPU Available)

Session: 2026-08-27 — Khazad-dum (.100) GPU AMD RX480 not detected after boot.

## Scenario

The `lms-amd-rx480` container (`lms-amd-node-isolated`) uses LM Studio / llmster
with the AMD RX480 GPU via Vulkan. After a warm boot, the GPU disappeared from
the PCI bus entirely (not even in `lspci`). The `gpu-recovery.sh` systemd
service tried 3 times and failed — the GPU needs a cold boot (full power off).

The user wanted LM Studio running anyway, in CPU mode, until the cold boot.

## Problems Encountered

### 1. Docker image `lms-node-amd:latest` was lost

No Dockerfile existed — the image had been built manually in a previous session
and never saved. The README in `produccion/lms-amd-rx480/` contained the base
image instructions.

**Fix**: Reconstructed a minimal Dockerfile from the README:

```dockerfile
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y \
    curl ca-certificates mesa-vulkan-drivers vulkan-tools libvulkan1 \
    pciutils clinfo procps iproute2 net-tools libatomic1 libgomp1 && \
    rm -rf /var/lib/apt/lists/*
```

Then installed LM Studio CLI into the persistent volume:

```bash
docker run --rm -v lms_amd_profile:/root/.lmstudio lms-node-amd:latest \
    bash -c 'curl -fsSL https://lmstudio.ai/install.sh | bash && /root/.lmstudio/bin/lms bootstrap -y'
```

### 2. Entrypoint.sh had a hard GPU guard that aborted on no GPU

The entrypoint checked for AMD GPU via `vulkaninfo | grep -iE "vendorID.*0x1002|deviceName.*AMD|Radeon"`
and called `exit 1` if not found. This caused a restart loop (restart: unless-stopped).

**Fix**: Backed up the original entrypoint and created a temporary version
that skips the GPU verification:

```bash
cp entrypoint.sh entrypoint.sh.orig  # preserve original
```

Temporary entrypoint removes the `vulkaninfo` guard and the `MESA_VK_DEVICE_SELECT`/
`DRI_PRIME`/`GGML_VK_VISIBLE_DEVICES` env vars (which are GPU-specific).
Everything else (llmster daemon, HTTP server, LMLink) stays the same.

### 3. docker-compose.yml referenced `/dev/dri` and `/dev/kfd` devices

Docker refuses to start the container: "error gathering device information
while adding custom device /dev/kfd: no such file or directory".

**Fix**: Created a temporary compose without the `devices:` section. The
`volumes` (lms_amd_profile, models, entrypoint) and `ports` stay the same.

### 4. Models path was a broken symlink

`/home/arkantu/.lmstudio/models -> /home/arkantu/produccion/modelos` existed
but `produccion/modelos` was empty (data migrated to NAS). The models are now
on .193 at `/mnt/Espacio-Servidor/backup_storage1tb/modelos/`, accessible from
.100 via SSHFS at `/mnt/pi-nas/raid-hdd/backup_storage1tb/modelos/`.

**Fix**: Created symlinks pointing to the SSHFS mount:

```bash
ln -sfn /mnt/pi-nas/raid-hdd/backup_storage1tb/modelos /home/arkantu/produccion/modelos
ln -sfn /mnt/pi-nas/raid-hdd/backup_storage1tb/modelos /home/arkantu/modelos_ssd_amd
```

The compose file references `/home/arkantu/modelos_ssd_amd` as a read-only
volume mount — the symlink makes it resolve to the SSHFS path transparently.

## Recovery Procedure (Summary)

1. Rebuild image from README if `lms-node-amd:latest` is missing.
2. Install LM Studio CLI into the `lms_amd_profile` volume.
3. Back up entrypoint.sh → entrypoint.sh.orig.
4. Create temporary entrypoint without GPU verification.
5. Create temporary compose without `devices:` section.
6. Ensure model symlinks resolve to SSHFS/NAS paths.
7. `docker compose up -d` — container starts in CPU mode.
8. Verify: `curl http://localhost:1235/api/v0/models` returns model list.
9. Verify LMLink: `lms link status` shows Online.

## Post-Cold-Boot Restoration

After a cold boot brings the GPU back:

1. Restore entrypoint: `cp entrypoint.sh.orig entrypoint.sh`
2. Restore compose with `devices:` section (see README for device paths).
3. `docker compose down && docker compose up -d`
4. Verify GPU detected: `docker logs lms-amd-node-isolated | grep "GPU AMD"`
5. Verify Vulkan: `docker exec lms-amd-node-isolated vulkaninfo | grep AMD`

## Key Files on .100

- `/home/arkantu/produccion/lms-amd-rx480/docker-compose.yml` — compose (temp modified)
- `/home/arkantu/produccion/lms-amd-rx480/entrypoint.sh` — entrypoint (temp modified)
- `/home/arkantu/produccion/lms-amd-rx480/entrypoint.sh.orig` — original entrypoint (backup)
- `/home/arkantu/produccion/lms-amd-rx480/Dockerfile` — reconstructed from README
- Docker volume `lms_amd_profile` — persistent LM Studio config + llmster binaries