# Migrating a Swarm Service from amd64 to arm64

When migrating a Docker Swarm service from x86_64 nodes to ARM64/aarch64 nodes
(e.g. moving from Intel to Raspberry Pi 5), three things must align or the
task stays `Pending` with "no suitable node":

1. **Image must be arm64** — build with buildx + QEMU or natively on an arm64 node.
2. **Registry must be accessible** — if HTTP/insecure, use a custom buildx builder
   with `buildkitd.toml` (see SKILL.md "Building ARM64 images for an HTTP registry").
3. **Service must NOT carry inherited `Platforms: [{Architecture: amd64}]`** —
   `docker service update --image` does NOT clear this. Must `docker service rm`
   and `docker stack deploy` from scratch.

## The Platform Inheritance Trap

This is the most common failure when migrating architectures. The sequence:

1. Service deployed with amd64 image → service records `Platforms: [{Architecture: amd64}]`
2. You build a new arm64 image and push it to the registry
3. `docker service update --image <new-arm64-image>` pulls the new image
4. BUT `.Spec.TaskTemplate.Placement.Platforms` still says `[{Architecture: amd64}]`
5. Task stays `Pending`: "no suitable node (scheduling constraints not satisfied)"

`service update --image` replaces the image reference but does NOT recalculate
the platform constraints from the new image manifest.

## Diagnostic Sequence

```bash
# 1. Check node architecture
ssh arkantu@<manager> "docker node inspect <node> --format '{{.Description.Platform.Architecture}}'"
# Should print: aarch64

# 2. Check the image manifest in the registry
curl -s http://<registry>:5555/v2/<image>/manifests/latest \
  -H 'Accept: application/vnd.docker.distribution.manifest.list.v2+json' \
  | python3 -m json.tool | grep architecture
# Should include: "architecture": "arm64"

# 3. Check the service's inherited platform constraint
ssh arkantu@<manager> "docker service inspect <svc> \
  --format '{{json .Spec.TaskTemplate.Placement}}'"
# If it shows [{Architecture: amd64}], that's the problem

# 4. Check task state for the "no suitable node" error
ssh arkantu@<manager> "docker service ps <svc> --no-trunc"
```

## Fix Sequence

```bash
# Remove the service entirely (clears inherited platform metadata)
ssh arkantu@<manager> "docker service rm <svc>"

# Redeploy from the stack file (fresh service reads platforms from new image)
ssh arkantu@<manager> "docker stack deploy -c <stack-file.yml> <stack-name>"

# Verify the task is now scheduled
ssh arkantu@<manager> "docker service ps <svc>"
# Should show: Running on <arm64-node>
```

## Building arm64 Images Natively (Avoids buildx Manifest Issues)

If `docker buildx build --push` to an HTTP registry produces an OCI index
manifest that swarm can't resolve (`MANIFEST_UNKNOWN: OCI index found, but
accept header does not support OCI indexes`), build natively on an arm64 node:

```bash
# On the arm64 node (e.g. RPi5 manager):
scp -r <build-context> arkantu@<arm64-node>:/tmp/<build-context>/
ssh arkantu@<arm64-node> "
  cd /tmp/<build-context> && \
  docker build -t <registry>:5555/<image>:latest . && \
  docker push <registry>:5555/<image>:latest
"
```

Native `docker build` on arm64 produces a Docker v2 manifest (single-arch)
that swarm resolves without issues. Tradeoff: no multi-arch manifests, but
for a homogeneous arm64 swarm, single-arch is fine.

## buildx Builder for HTTP Insecure Registry

When using buildx (cross-compile from amd64 host), create a custom builder
with insecure registry config:

```bash
cat > /tmp/buildkitd.toml <<'EOF'
[registry."192.168.0.101:5555"]
  http = true
  insecure = true
EOF

docker buildx create --name wp-builder \
  --driver docker-container \
  --config /tmp/buildkitd.toml \
  --platform linux/arm64

docker buildx build --builder wp-builder \
  --platform linux/arm64 \
  -t 192.168.0.101:5555/<image>:latest \
  --push .
```

**Prerequisite**: QEMU binfmt registration:
`docker run --privileged --rm tonistiigi/binfmt --install all`

**Pitfall**: buildx may produce OCI index manifests that some Docker swarm
versions can't resolve. If `MANIFEST_UNKNOWN` occurs after buildx push, fall
back to native build on the arm64 node (above).