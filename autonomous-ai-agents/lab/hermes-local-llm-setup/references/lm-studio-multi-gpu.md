# Multi-GPU LM Studio Setup for Hermes Agent

Real-world setup: two LM Studio instances on different GPUs, each running
llama.cpp optimized for a specific hardware backend.

## Hardware

- **GPU 1**: Intel Arc (drivers current, llama.cpp with Intel SYCL backend)
- **GPU 2**: AMD RX 480 (via llmlink, llama.cpp with OpenCL/Vulkan backend)

## Instance Discovery

Each LM Studio instance runs on a different port. Default is 1234; the second
instance uses 1235 (or whatever you configured in LM Studio settings).

Verify both are running:

```bash
# Instance 1 (Intel Arc)
curl -s http://127.0.0.1:1234/v1/models | python3 -c "
import sys, json; [print(m['id']) for m in json.load(sys.stdin)['data']]"

# Instance 2 (AMD RX 480)
curl -s http://127.0.0.1:1235/v1/models | python3 -c "
import sys, json; [print(m['id']) for m in json.load(sys.stdin)['data']]"
```

Check which models are actually loaded in VRAM (not just available):

```bash
curl -s http://127.0.0.1:1234/api/v0/models | python3 -c "
import sys, json
for m in json.load(sys.stdin).get('data', []):
    if m.get('state') == 'loaded':
        print(f'{m[\"id\"]} — loaded in VRAM')"
```

## Registry Push for Docker Swarm

When adding the built app to a Docker Swarm stack, the local registry
is at `192.168.0.101:5555` (HTTP, not HTTPS — configured as insecure
registry in `/etc/docker/daemon.json`).

The hostname `raspberrypi5-1-nas` may not resolve via DNS. Use the IP
directly for tag/push:

```bash
docker build -t 192.168.0.101:5555/seegar-andersen:latest .
docker push 192.168.0.101:5555/seegar-andersen:latest
```

## GitHub Push with Workflow Scope Limitation

If `gh auth status` shows a token without `workflow` scope, pushing commits
that touch `.github/workflows/` will be rejected:

```
refusing to allow a Personal Access Token to create or update workflow
without `workflow` scope
```

**Fix**: Reset to the remote HEAD, restore workflow files from origin, then
commit only the non-workflow changes:

```bash
git reset --soft origin/master
git checkout origin/master -- .github/workflows/
git add <your-files-only>
git commit -m "feat: your message"
git push origin master
```

## Docker Compose Service Entry

```yaml
seegar-andersen:
  image: 192.168.0.101:5555/seegar-andersen:latest
  networks:
    - webapps
  ports:
    - "8128:8080"
  deploy:
    replicas: 1
    restart_policy:
      condition: on-failure
  healthcheck:
    test: ["CMD-SHELL", "curl -f http://localhost:8080/ || exit 1"]
    interval: 30s
    timeout: 5s
    retries: 3
    start_period: 10s
```

Pick the next available port by scanning existing entries:
```bash
grep -oP '"(\d+):' docker-compose.yml | grep -oP '\d+' | sort -n | tail -1
# Use next number (e.g., 8128 if last is 8127)
```