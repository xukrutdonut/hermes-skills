# Swarm Service Rolling Update Workflow

Deploy an updated image for a Swarm service without redeploying the whole stack (keeps env/endpoint overrides pinned in the stack yml).

## Workflow

1. Backup the deployed file before editing it in place on the node: `cp file file.bak.<tag>-$(date +%s)`. `sed -i` on remote files is fragile — prefer scp'ing a locally-patched and lint-verified file, or a python3 heredoc `s.replace()` rewrite when editing remotely.
2. Build and push from the node holding the source dir (the stack's build context):

   ```sh
   docker build -q -t <registry>/<image>:latest .
   docker push <registry>/<image>:latest
   ```

3. Find the EXACT service name before updating — never guess from the compose file's intent: service names are `<stack>_<name>` as declared in the yml, not the directory or human label.

   ```sh
   docker stack services <stack>
   docker service ls --format "{{.Name}} {{.Image}}"
   ```

4. Update with `--force` + `--image` so it pulls even if the tag is unchanged:

   ```sh
   docker service update --force --image <registry>/<image>:latest <service_name>
   ```

   Verify convergence with `docker service ps <service> --no-trunc | head` and confirm the running task matches the new image digest.

5. Validate the running container: `CID=$(docker ps -q -f name=<service>)`, then `docker logs $CID` — check for the expected startup line and absence of WARN/ERROR before declaring done. Force a fresh cycle if the service is idle (`docker service update --force` again, or exercise the real entry point) before judging the fix.

## Pitfalls

- **`docker service update --force` alone does NOT pull a rebuilt image with the same tag** — pass `--image` explicitly, or the task may keep running the old digest.
- **`service not found` after a rename**: compose keys like `editorial-reviewer` map to whatever the yml actually declares; always resolve via `docker stack services`.
- **Env vars in the stack yml are not carried by `service update` flags** — if the yml pins endpoints/models (e.g. a single LLM endpoint, no fallback), re-check the deployed container's env after update (`docker exec $CID printenv | grep <KEY>`) to confirm nothing rotated.
- **`sed -i` inside an SSH one-liner can silently fail** — verify the edited file (grep the change) before building; fall back to a python3 heredoc replace.
- **Dockerfile base image gaps surface only at runtime inside the container** (e.g. `nc: not found` when a ProxyCommand needs it) — after any container change, smoke-test the real path from inside the container (`docker exec $CID python3 -c ...` or the actual ssh/scp command) rather than trusting the build.
- **`docker exec $CID python3 - <<EOF` over double-SSH loses the heredoc** — outer shell consumes it; use `python3 -c "..."` with escaped quotes instead.
