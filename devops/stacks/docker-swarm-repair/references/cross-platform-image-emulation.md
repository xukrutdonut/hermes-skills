# Cross-Platform Image Emulation on ARM64 Swarm Nodes

## Problem

Docker Swarm services with images built for `linux/amd64` fail to deploy on ARM64 nodes (Raspberry Pi 5, etc.) when:
- The private registry lost the image manifests (catalog lists the image but `tags/list` returns `NAME_UNKNOWN`)
- The original image needs to be replaced with an official multi-arch image
- The service has a `platform: linux/amd64` placement constraint that blocks scheduling on arm64 nodes

## Solution: QEMU binfmt_misc + Remove Platform Constraints

### 1. Install QEMU binfmt_misc on all swarm nodes

```bash
# On each ARM64 node that needs to run amd64 images:
sudo docker run --privileged --rm tonistiigi/binfmt --install all

# Verify:
sudo cat /proc/sys/fs/binfmt_misc/qemu-x86_64
# Should show: interpreter /usr/bin/qemu-x86_64 ... enabled
```

This registers QEMU as the binary handler for x86_64 executables in the kernel. Docker will automatically use it when pulling and running amd64 images on arm64 hosts.

### 2. Pull amd64 images explicitly

```bash
# Pull with explicit platform:
sudo docker pull --platform linux/amd64 <image>:<tag>
```

### 3. Remove platform placement constraints from the service

Docker Swarm compose files don't have a `--platform` flag equivalent. If a service was created with a platform constraint, you need to remove it via the Docker API:

```bash
# Find the service's current placement constraints:
sudo docker service inspect <service-name> --format '{{json .Spec.TaskTemplate.Placement}}' | python3 -m json.tool

# If platform constraint exists, update the service to remove it:
# Use the Docker API directly (swarm CLI doesn't support removing constraints):
sudo curl --unix-socket /var/run/docker.sock \
  -X POST \
  -H "Content-Type: application/json" \
  "http://localhost/services/<service-name>/update?version=<current-version>" \
  -d '{
    "TaskTemplate": {
      "Placement": {
        "Constraints": ["node.hostname != some-node"]
      }
    }
  }'
```

**Simpler approach**: Just `docker service update --force <service-name>` after the image has been pulled and binfmt is installed. The scheduler will place it on any available node.

### 4. Update the compose file for persistence

```yaml
# Remove any platform: linux/amd64 line from the service definition
# Change the image to a multi-arch or official one:
services:
  my-service:
    image: registry.gitlab.com/crafty-controller/crafty-4:latest  # multi-arch
    # image: bateau/openttd:latest  # amd64-only but works via QEMU
    deploy:
      placement:
        constraints:
          - node.hostname != raspberrypi5-3-gpu  # no platform constraint
```

## Registry Manifest Loss

### Symptom

Images appear in the registry catalog but tags/list returns NAME_UNKNOWN:

```bash
curl http://<registry>:5555/v2/_catalog
# {"repositories": ["crafty-4", "openttd", "retroarch"]}

curl http://<registry>:5555/v2/crafty-4/tags/list
# {"name":"crafty-4","errors":[{"code":"NAME_UNKNOWN","message":"repository name not known to registry"}]}
```

### Cause

The registry lost its blob/manifest data (disk corruption, accidental deletion, registry restart without proper volume mount). The catalog index is stale but the actual image layers are gone.

### Fix

Replace with official images from public registries. The original custom images cannot be recovered without a backup of the registry data volume.

1. Identify what the image was (check compose files, git history)
2. Find an equivalent official or community image on Docker Hub / GitLab Container Registry
3. Update the compose file with the new image
4. `docker service update --image <new-image> <service-name>` or `docker stack deploy` with updated compose

## Performance Notes

- QEMU emulation has significant overhead (~3-10x slower than native). Use it only when no arm64 image exists.
- For gaming/media services (retroarch, openttd), the overhead is usually acceptable.
- For compute-heavy services, prefer native arm64 images or multi-arch images.

## Pitfalls

- **binfmt_misc doesn't survive reboot on some kernels**: Re-run the `tonistiigi/binfmt --install all` command after kernel updates or reboots if amd64 images suddenly fail again.
- **Pull timeout on large images**: RetroArch image is ~1GB+; SSH pull commands can timeout at 180s. Use `background=true` with `notify_on_complete=true` or run `docker pull` in a `screen`/`tmux` session.
- **Docker API version**: The `services/<name>/update` endpoint requires the current version number from `docker service inspect`. Increment it from the returned `Version.Index`.
- **Slim images missing curl**: When using a minimal image (e.g. `python:slim`), `curl` may not be installed. Disable healthchecks in the compose file or install curl in a custom image.