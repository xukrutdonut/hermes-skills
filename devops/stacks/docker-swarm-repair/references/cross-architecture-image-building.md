# Cross-Architecture Image Building for ARM64 Swarm

## Problem

Building images on an x86_64 host (e.g. khazad-dum) for deployment on ARM64
swarm nodes (e.g. RPi5 cluster) involves multiple failure modes that each
block deployment:

1. **QEMU cross-compile not available**: `docker buildx build --platform linux/arm64`
   with the default builder fails with "exec format error" if QEMU binfmt_misc
   is not registered.
2. **Buildx OCI manifest types (Docker 29.x)**: Docker 29.x buildx generates OCI
   manifests by default. The manifest **mediaType** determines whether Swarm can
   schedule the task. See "Docker 29.x Manifest Types" section below — this is
   the most common blocker and the most commonly misdiagnosed one.
3. **Stale platform constraint**: After replacing an amd64 image with an arm64
   one, `docker stack deploy` may still fail with "no suitable node" because
   the service spec retains `Placement.Platforms: [{Architecture: "amd64"}]`
   from the previous deployment.

## Docker 29.x Manifest Types and Swarm Scheduling (CRITICAL)

Docker 29.x buildx generates OCI manifests by default, and the manifest
**mediaType** determines whether Swarm can schedule the task. This is a
separate issue from architecture matching — an arm64 image on arm64
nodes will STILL fail if the manifest type is wrong.

### The three manifest types

| mediaType | Produced by | Swarm accepts? |
|-----------|-------------|----------------|
| `application/vnd.docker.distribution.manifest.v2+json` | Plain `docker build` (legacy builder) | YES |
| `application/vnd.oci.image.manifest.v1+json` | `buildx --output type=docker --provenance=false` | **NO** |
| `application/vnd.oci.image.index.v1+json` | `buildx` default (with provenance/attestations) | YES |

### The trap: `--provenance=false` on Docker 29.x

The commonly recommended fix `docker buildx build --output type=docker
--provenance=false` was supposed to produce a classic Docker v2 manifest.
On Docker 29.x it does NOT — it produces an OCI **manifest** (not index),
which Swarm rejects with:

```
no suitable node (unsupported platform on 3 nodes)
```

even when architecture matches (arm64 image, aarch64 nodes). Swarm treats
an OCI manifest as having an implicit single-platform entry but does not
parse it the same way as an OCI index.

### What works on Docker 29.x

**Option A — Default buildx (WITH provenance)**:
```bash
docker buildx build --platform linux/arm64 --output type=docker -t <image>:<tag> .
# Produces: application/vnd.oci.image.index.v1+json  -> Swarm accepts
```

The attestation manifests wrap the image in an index, which Swarm can
schedule. This is the same format that working services (e.g. jupyterhub)
use.

**Option B — Plain docker build (no buildx)**:
```bash
DOCKER_BUILDKIT=0 docker build -t <image>:<tag> .
# Produces: application/vnd.docker.distribution.manifest.v2+json  -> Swarm accepts
```

**Option C — Native build on ARM64 node** (see "Build Natively" below):
```bash
ssh user@arm64-node "cd /tmp/<build-dir> && docker build -t <image>:<tag> ."
```

### How to check the manifest type

```bash
docker image inspect <image>:<tag> --format '{{.Descriptor.MediaType}}'
# application/vnd.oci.image.index.v1+json     -> OK (Swarm accepts)
# application/vnd.oci.image.manifest.v1+json  -> BROKEN (Swarm rejects)
# application/vnd.docker.distribution.manifest.v2+json -> OK
```

### Comparing against a known-working image

When diagnosing "unsupported platform", compare the failing image's
mediaType against an image from a service that IS running:

```bash
# Working service image
docker image inspect <working-image> --format '{{.Descriptor.MediaType}}'
# Failing service image
docker image inspect <failing-image> --format '{{.Descriptor.MediaType}}'
```

If the working image shows `image.index.v1+json` and the failing one shows
`image.manifest.v1+json`, the manifest type is the problem — not the
architecture.

### aarch64 vs arm64 is NOT the problem

Docker nodes may report `Architecture: "aarch64"` while images are tagged
`arm64`. Docker Swarm DOES treat these as equivalent for scheduling
(verified: jupyterhub image tagged arm64 runs fine on nodes reporting
aarch64). Do NOT waste time trying to build an `aarch64`-tagged image —
the issue is the manifest mediaType, not the architecture string.

## Distributing images without a registry (docker save/load)

When the private registry has corrupted/missing blobs (>50% loss from
GlusterFS degradation in this homelab), `docker push` succeeds but
`docker pull` from other nodes fails. Use `docker save/load` to
distribute images directly:

```bash
# On the build node: save image as tar
docker save <image>:<tag> -o /tmp/<image>.tar

# Copy to each swarm node and load
for node in 192.168.0.105 192.168.0.193 192.168.0.80; do
  cat /tmp/<image>.tar | ssh arkantu@$node "docker load"
done

# Deploy with local image name (no registry prefix)
docker service update --force --image <image>:<tag> <stack>_<service>
```

**Important**: The compose file / service image must NOT reference the
registry (`192.168.0.101:5555/<image>`) — use the local tag only
(`<image>:<tag>`). Otherwise Swarm tries to pull from the broken registry.

**scp fallback**: If `scp` fails with "no sftp-server" (minimal SSH
installs), pipe through cat:
```bash
cat /tmp/<image>.tar | ssh arkantu@$node "cat > /tmp/<image>.tar"
ssh arkantu@$node "docker load -i /tmp/<image>.tar"
```

## Solution: Build Natively on the Target Node

When the target ARM64 node is accessible via SSH and has Docker installed,
build directly on it. This avoids QEMU, OCI index issues, and manifest
compatibility problems entirely.

### Step 1: Copy build context to the target node

```bash
# Create a temp build dir on the target node
ssh user@arm64-node "mkdir -p /tmp/<build-dir>"

# Copy all build files (Dockerfile, source code, etc.)
scp -r Dockerfile src/ requirements.txt user@arm64-node:/tmp/<build-dir>/
```

### Step 2: Build natively on the ARM64 node

```bash
ssh user@arm64-node "cd /tmp/<build-dir> && \
  docker build -t <registry>:5555/<image>:<tag> ."
```

This produces a native arm64 image with a standard Docker v2 manifest —
fully compatible with private registries and swarm scheduling.

### Step 3: Push to the registry

```bash
ssh user@arm64-node "docker push <registry>:5555/<image>:<tag>"
```

The target node must have the insecure registry configured in
`/etc/docker/daemon.json`:
```json
{"insecure-registries": ["192.168.0.101:5555"]}
```

### Step 4: Remove old service and redeploy from scratch

```bash
# CRITICAL: docker service update --image does NOT clear stale platform constraints
docker -H ssh://user@<manager-ip> service rm <stack>_<service>
docker -H ssh://user@<manager-ip> stack deploy -c <compose-file> <stack>
```

### Step 5: Verify

```bash
# Service should show 1/1 replicas
docker -H ssh://user@<manager-ip> service ls | grep <service>

# Task should be Running on the target node
docker -H ssh://user@<manager-ip> service ps <service>

# Check platform is correct
docker -H ssh://user@<manager-ip> service inspect <stack>_<service> \
  --format '{{json .Spec.TaskTemplate.Placement}}' | python3 -m json.tool
# Should show Architecture: "arm64" or no Platforms constraint at all
```

## When to use buildx instead

Use the buildx approach (with insecure registry config) when:
- The target ARM64 node is not accessible via SSH
- You need multi-arch images (both amd64 and arm64 in one manifest)
- QEMU binfmt is already registered and working

Buildx builder config for insecure HTTP registry:
```toml
# /tmp/buildkitd.toml
[registry."192.168.0.101:5555"]
  http = true
  insecure = true
```

```bash
# Docker 29.x: use default provenance (NOT --provenance=false) so the
# output is an OCI image INDEX, which Swarm can schedule.
docker buildx create --name <builder-name> \
  --driver docker-container \
  --config /tmp/buildkitd.toml \
  --platform linux/arm64

docker buildx build --builder <builder-name> \
  --platform linux/arm64 \
  -t 192.168.0.101:5555/<image>:<tag> \
  --push .
```

**Caveat (Docker 29.x)**: If the registry or downstream daemons can't
parse OCI indexes, fall back to the native build approach (Option C
above) or use `docker save/load` to bypass the registry entirely.
Do NOT use `--provenance=false --output type=docker` as a workaround —
on Docker 29.x it produces an OCI manifest (not index) that Swarm
rejects.

## Diagnostic Commands

```bash
# Check image manifest mediaType (MOST IMPORTANT diagnostic for "unsupported platform"):
docker image inspect <image>:<tag> --format '{{.Descriptor.MediaType}}'

# Check what architecture a service's image is:
docker -H ssh://user@<manager-ip> service inspect <service> \
  --format '{{json .Spec.TaskTemplate.ContainerSpec.Image}}'

# Check node platforms:
docker -H ssh://user@<manager-ip> node inspect <node-name> \
  --format '{{json .Description.Platform}}'

# Check if image exists in registry:
curl http://<registry>:5555/v2/<image>/tags/list
curl http://<registry>:5555/v2/<image>/manifests/<tag> \
  -H "Accept: application/vnd.docker.distribution.manifest.v2+json"

# List registry catalog:
curl http://<registry>:5555/v2/_catalog
```

## Session References

- **wp-multilingual-translator**: Source host khazad-dum (x86_64), target
  3x RPi5 (aarch64), manager at 192.168.0.105. buildx builder `wp-builder`
  produced OCI indexes. Native build on .105 via SSH produced clean Docker
  v2 manifest. `docker service rm` + fresh `stack deploy` cleared stale
  platform constraint.
- **doc2hpo static recreation (2026-09-22)**: Built on manager .105 with
  `buildx --provenance=false --output type=docker` -> produced OCI manifest
  (NOT index) -> Swarm rejected "unsupported platform on 3 nodes". Fixed
  by rebuilding with default provenance (buildx without --provenance=false)
  -> produced OCI image index -> Swarm accepted. Verified that jupyterhub
  (working service) uses `image.index.v1+json` while the failing image used
  `image.manifest.v1+json`. Registry had >50% blob loss so image was
  distributed via `docker save/load` to all 3 nodes (105, 193, 080).
- **wp-editorial-reviewer zotero-mcp integration (2026-09-23)**: Built on
  x86_64 (khazad-dum) with buildx `--provenance=false` -> OCI manifest ->
  registry returned "no such manifest" and Swarm "unsupported platform on
  1 node" (the NAS node, while 2 others had "scheduling constraints not
  satisfied"). Even buildx with `--provenance=false` on Docker 29.x
  produced OCI, not Docker v2. Fixed by copying source to manager .105
  via scp and building with `DOCKER_BUILDKIT=0 docker build` natively on
  arm64 -> Docker v2 manifest -> push succeeded -> Swarm scheduled 1/1.
  Key lesson: when the registry is an old Docker distribution on Pi,
  `DOCKER_BUILDKIT=0` on the target node is the most reliable path, not
  buildx with any flag combination.