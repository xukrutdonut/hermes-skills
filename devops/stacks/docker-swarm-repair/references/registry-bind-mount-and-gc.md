# Registry Bind Mount Path Mismatch & Garbage Collection

Session: 2026-09-21 — diagnosing and fixing a registry:2 container whose
catalog appeared empty (`repositories: []`) after GlusterFS migration,
plus corrupt blob recovery and garbage collection.

## Problem 1: Empty Catalog After Migration

### Symptom

```bash
curl -s http://127.0.0.1:5555/v2/_catalog
{"repositories": []}
```

All services depending on the registry fail with "image not found" or
"manifest unknown". The registry container is Running and healthy, but
sees no images.

### Root Cause: Bind Mount Path Mismatch

registry:2 uses `REGISTRY_STORAGE_FILESYSTEM_ROOTDIRECTORY=/var/lib/registry`
and stores blobs under `/var/lib/registry/docker/registry/v2/...`. The
`docker/` level is part of the internal directory structure, not
something you add manually in the bind mount source.

The incorrect bind mount was:
```
source=/mnt/swarm-gluster/swarm-storage/registry-data/docker
target=/var/lib/registry
```

This caused the container to see:
```
/var/lib/registry/registry/v2/...    (missing the "docker/" level)
```

instead of the correct:
```
/var/lib/registry/docker/registry/v2/...
```

### Fix

Change the bind mount source one level UP (remove the trailing `/docker`):

```bash
# Inspect current mount
docker service inspect registry --format '{{json .Spec.TaskTemplate.ContainerSpec.Mounts}}' | python3 -m json.tool

# Update: remove old mount, add correct one
docker service update registry \
  --mount-rm type=bind,source=/mnt/swarm-gluster/swarm-storage/registry-data/docker,target=/var/lib/registry \
  --mount-add type=bind,source=/mnt/swarm-gluster/swarm-storage/registry-data,target=/var/lib/registry
```

After the update, verify:
```bash
curl -s http://127.0.0.1:5555/v2/_catalog
# Should list all repositories
```

**Key insight**: The registry data on disk is stored as
`<root>/docker/registry/v2/...`. The bind mount source must point to the
directory that CONTAINS `docker/`, not to `docker/` itself. If the
catalog is empty but the data exists on disk, check whether the container
sees the `docker/` directory level.

## Problem 2: Corrupt Blobs — "manifest unknown"

### Symptom

After fixing the catalog, a service fails to pull its image:
```
docker service ps <service> --no-trunc
# Error: manifest unknown
```

### Root Cause: Empty Blob Directories

During GlusterFS migration (brick data loss, split-brain, or incomplete
copy), blob directories exist but their content is empty. The manifest
references a blob SHA (e.g. `sha256:77992e...`), the blob directory
exists at `blobs/sha256/77/77992e.../data`, but `data` is 0 bytes or
missing.

### Diagnosis

```bash
# Find the blob path from the error message
BLOB_SHA="77992e..."
# Check the blob directory
sudo ls -la /mnt/swarm-gluster/swarm-storage/registry-data/docker/registry/v2/blobs/sha256/77/${BLOB_SHA}/
# If data file is 0 bytes or missing → blob is corrupt
```

### Fix: Delete Corrupt Repo + Rebuild or Switch Image

1. Delete the corrupt repository from the registry filesystem:
   ```bash
   sudo rm -rf /mnt/swarm-gluster/swarm-storage/registry-data/docker/registry/v2/repositories/<corrupt-repo>/
   ```

2. Run garbage collection (see Problem 3 below) to clean orphaned blobs.

3. Either rebuild and push the image, or switch the service to a public
   image:
   ```bash
   # Switch to public image (fastest recovery)
   docker service update <service> --image flcontainers/guacamole:latest

   # Or rebuild and push to private registry
   docker build -t 192.168.0.101:5555/<image>:<tag> .
   docker push 192.168.0.101:5555/<image>:<tag>
   docker service update <service> --image 192.168.0.101:5555/<image>:<tag>
   ```

**Note**: On ARM SBCs (RPi3B, armhf), `docker build` pulling base images
from Docker Hub can be extremely slow (300s+ timeout). Prefer switching
to a pre-built public image when possible, or pull the base image
separately first with a longer timeout.

## Problem 3: Garbage Collection — Binary Not in PATH

### Symptom

```bash
docker exec $(docker ps -q --filter name=registry) garbage-collect /etc/docker/registry/config.yml
# garbage-collect: executable file not found in $PATH
```

### Root Cause

In the registry:2 image, the binary is `registry` (at `/bin/registry`),
not a standalone `garbage-collect` command. `garbage-collect` is a
subcommand.

### Fix

```bash
docker exec $(docker ps -q --filter name=registry) /bin/registry garbage-collect /etc/docker/registry/config.yml
```

**Note**: This can be run while the registry is live (no need to stop
the service). The GC marks blobs not referenced by any manifest for
deletion. After deleting corrupt repos (Problem 2), always run GC to
clean up the orphaned blob directories they leave behind.

### Verify GC Ran

```bash
# Check catalog is clean (corrupt repos should be gone)
curl -s http://127.0.0.1:5555/v2/_catalog | python3 -m json.tool

# List tags for a specific repo to confirm integrity
curl -s http://127.0.0.1:5555/v2/<repo>/tags/list
```

## Problem 4: Bind Mount Points to Empty Local Dir (Not GlusterFS)

### Symptom

Registry starts (1/1 Running) but catalog is empty. The bind mount source
path exists but is a newly-created empty local directory, not the GlusterFS
path where data actually lives.

### Root Cause

When a stack file is redeployed or migrated, the bind mount source path may
be accidentally changed to a local path that doesn't contain registry data.
For example:
- Wrong: `/mnt/rpi3b-gluster/security-stack/registry` (empty local dir)
- Correct: `/mnt/swarm-gluster/swarm-storage/registry-data/docker/registry`

The Docker daemon creates missing bind mount source directories
automatically, so no error is raised — the container just sees an empty
filesystem.

### Fix

Patch the compose/stack file to point to the correct GlusterFS path and
redeploy:

```bash
# In the stack .yml file, fix the volumes section:
# WRONG:
#   - /mnt/rpi3b-gluster/security-stack/registry:/var/lib/registry
# CORRECT:
#   - /mnt/swarm-gluster/swarm-storage/registry-data/docker/registry:/var/lib/registry

docker stack deploy -c <fixed-stack-file>.yml security-stack
```

### Key Insight

Always verify the bind mount source contains `docker/registry/v2/` before
deploying. A quick check:

```bash
ls /mnt/<path>/docker/registry/v2/repositories/ 2>/dev/null | head
# If empty or "No such file" -> wrong mount path
```

## Problem 5: Systemic GlusterFS Blob Loss (>50% blobs missing)

### Symptom

After fixing the bind mount, catalog lists repositories but pulls fail with
"manifest unknown" or "blob unknown". Checking blob directories reveals
many are empty: the `data` file is missing or 0 bytes.

```bash
# Count total blob dirs vs dirs with actual data
BLOB_BASE=/mnt/swarm-gluster/swarm-storage/registry-data/docker/registry/v2/blobs/sha256
TOTAL=$(find $BLOB_BASE -maxdepth 2 -type d | wc -l)
WITH_DATA=$(find $BLOB_BASE -maxdepth 2 -name data -size +0 | wc -l)
echo "$WITH_DATA / $TOTAL blobs have data"
# e.g. "495 / 1035 blobs have data" -> >50% loss
```

### Root Cause

GlusterFS brick degradation, split-brain, or incomplete migration causes
blob data files to be lost while directory structure survives. The registry
catalog index persists in the DB but referenced blobs are gone.

### Workaround: Bypass the Registry Entirely

When blob loss is this severe, the registry cannot be trusted for new
pulls. Instead of trying to rebuild the registry data, distribute images
directly using `docker save/load`:

```bash
# Build image on one node
docker buildx build --platform linux/arm64 --output type=docker -t <image>:<tag> .

# Save as tar and load on all swarm nodes
docker save <image>:<tag> -o /tmp/<image>.tar
for node in <manager-ip> <nas-ip> <worker-ip>; do
  cat /tmp/<image>.tar | ssh arkantu@$node "docker load"
done

# Deploy with local tag (NO registry prefix)
docker service update --force --image <image>:<tag> <stack>_<service>
```

**Important**: The compose file image reference must be changed from
`192.168.0.101:5555/<image>:<tag>` to just `<image>:<tag>` so Swarm
doesn't attempt to pull from the broken registry.

See `references/cross-architecture-image-building.md` -> "Distributing
images without a registry" for the full procedure including Docker 29.x
manifest type considerations.

## Post-Fix Verification

After all fixes (bind mount, corrupt repo deletion, GC, or registry bypass):

```bash
# All services operational
docker service ls  # all 1/1 or 4/4

# Registry catalog clean (if registry is still in use)
curl -s http://127.0.0.1:5555/v2/_catalog
# Should list all valid repos, no corrupt ones

# If bypassing registry: verify local image exists on each node
ssh arkantu@<node> "docker image inspect <image>:<tag> --format '{{.Descriptor.MediaType}}'"
# Should show a Swarm-acceptable mediaType (see cross-architecture-image-building.md)
```