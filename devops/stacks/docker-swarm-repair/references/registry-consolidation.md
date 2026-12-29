# Registry Consolidation Session Transcript

## Context

- **Swarm**: 3 nodes (all aarch64/Linux): raspberrypi5-2-manager (.105, Leader),
  raspberrypi5-1-nas (.193), raspberrypi5-4-hailo (.80)
- **Build server**: Khazad-dum (.100, not part of swarm)
- **Registry host**: rpi3b-1 (.101) -- runs registry:2 on port 5555 (HTTP)
- **Active registry**: 192.168.0.101:5555 (HTTP, insecure)
- **Obsolete registries**: 192.168.0.105:5555, 192.168.0.193:5555,
  localhost:5555, raspberrypi5-1-nas:5555, raspberrypi5-2-manager:5555,
  192.168.0.101:5000 (wrong port)

## Problem

14 services across two stacks (webapps-static, webapps-static-stack) were at
0 replicas because they referenced images from obsolete registries that were
down. The active registry at 192.168.0.101:5555 had most images, but stack
files and daemon.json configs across 5 systems still pointed to old
registries.

## Phase 1: Stack File Cleanup

### Files affected

**Khazad-dum (local, .100):**
- /home/arkantu/produccion/webapps-static.yml (12 refs to raspberrypi5-1-nas:5555)
- /home/arkantu/produccion/webapps-static-stack/docker-compose.yml (15 refs)

**Manager (.105):**
- /home/arkantu/produccion/swarm-stacks/webapps-static-stack/docker-compose.yml (15+ refs)
- /home/arkantu/produccion/swarm-stacks/gaming/docker-compose.yml (3 refs to .193:5555)
- /home/arkantu/produccion/swarm-stacks/immich-stack/docker-compose.yml (1 ref to .193:5555)
- /home/arkantu/produccion/swarm-stacks/webapps-static-stack/haizea-llevant/docker-compose.yml (1 ref)

### Method

Used Python with base64 encode/decode over SSH (sed -i and heredoc fail on
some ARM64 SBCs):

```python
import base64
# Read remote file
content = ssh_cat("/home/arkantu/produccion/webapps-static.yml")
# Replace all old registry patterns
content = content.replace("raspberrypi5-1-nas:5555", "192.168.0.101:5555")
content = content.replace("192.168.0.105:5555", "192.168.0.101:5555")
content = content.replace("192.168.0.193:5555", "192.168.0.101:5555")
# Write back via base64
b64 = base64.b64encode(content.encode()).decode()
ssh_run(f"echo {b64} | base64 -d > /path/to/file")
```

Total: 53 registry references replaced across 6 files on 2 systems.

## Phase 2: daemon.json Cleanup

### Before (insecure-registries entries per node)

| Node | Old entries |
|------|-------------|
| Khazad-dum (.100) | .101:5555, .105:5555, .193:5555 |
| Manager (.105) | .101:5555, .101:5000, .105:5555, .193:5555, localhost:5555, rpi5-1-nas:5555, rpi5-2-manager:5555 |
| NAS (.193) | .193:5555, .101:5555, .105:5555, localhost:5555, rpi5-1-nas:5555, rpi5-2-manager:5555 |
| Hailo (.80) | .101:5555, .105:5555, rpi5-1-nas:5555, .193:5555 |
| rpi3b-1 (.101) | .101:5000 (wrong port!) |

### After (all nodes)

```json
{ "insecure-registries": ["192.168.0.101:5555"] }
```

Each node preserved its other daemon.json keys (data-root, log-driver,
log-opts, userland-proxy).

### Method

Same base64-over-SSH pattern. Each config written as JSON, encoded, piped
through `base64 -d | sudo tee /etc/docker/daemon.json`.

### Docker restart

Restarted Docker on all 5 nodes: `sudo systemctl restart docker`. Order:
non-swarm first (Khazad-dum), then rpi3b-1 (registry host), then workers
(NAS, hailo), then manager last.

Verified after restart:
```
docker info | grep -A2 "Insecure Registries"
Insecure Registries:
  192.168.0.101:5555
  ::1/128
```

### Post-restart reconvergence

After Docker restart, ~10 services showed reduced replicas for 1-2 minutes.
Two services (gmfcs, phenomiser-viewer) got stuck with "no suitable node
(max replicas per node limit exceed)" -- cleared with:
```bash
docker service update --force webapps-static_gmfcs
docker service update --force webapps-static_phenomiser-viewer
```

Final state: 22/22 services UP.

## Phase 3: Image Recovery and Optimization

### Recovering pai-builder from dangling layer

The pai-builder image appeared completely lost -- no Dockerfile, no source
code, no image in any registry. But `docker images -a` on the NAS (.193)
revealed it as an untagged layer:

```bash
ssh arkantu@192.168.0.193 "docker images -a --format '{{.Repository}}:{{.Tag}}\t{{.ID}}\t{{.Size}}' | grep pai"
# 192.168.0.105:5555/pai-builder:<none>  e8f42c1e8420  61.8MB
```

Recovered by retagging and pushing:
```bash
docker tag e8f42c1e8420 192.168.0.101:5555/pai-builder:latest
docker push 192.168.0.101:5555/pai-builder:latest
docker service update --force --image 192.168.0.101:5555/pai-builder:latest webapps-static-stack_pai-builder
```

### Image optimization results

| Image | Before | After | Reduction | Method |
|-------|--------|-------|-----------|--------|
| morphology-atlas | 852MB | 97MB | 89% | Exclude images/ from build, mount as bind volume |
| pdftoedf-web | 1.07GB | 92MB | 91% | Multi-stage: node:20-alpine build -> nginx:alpine serve |

## Key Takeaways

1. **daemon.json is half the migration**: Stack files point to registries, but
   the Docker daemon itself must also know about the target registry via
   insecure-registries. Both must be updated.
2. **Dangling images survive registry loss**: Even when a registry is
   completely down and its data lost, images may persist on swarm nodes as
   untagged layers. Always check `docker images -a` before rebuilding.
3. **Base64 over SSH is the reliable remote write method**: sed -i and heredoc
   fail on some ARM64 SBCs. Python + base64 encode/decode works everywhere.
4. **Restart Docker to apply daemon.json**: Changes to insecure-registries
   require `systemctl restart docker`. Services will reconverge in 1-2 min.
5. **Force-update stuck services after daemon restart**: "no suitable node
   (max replicas per node limit exceed)" is stale scheduling state, cleared
   by `docker service update --force`.
6. **Image optimization via bind mounts + multi-stage builds**: On
   resource-constrained ARM64 nodes, excluding large static dirs from images
   (mounting them as bind volumes) and multi-stage builds reduce image size
   by 89-91%, significantly faster pulls and less registry storage.