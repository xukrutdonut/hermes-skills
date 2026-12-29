# Deploying Hermes Agent in Docker

Hermes ships an official image `nousresearch/hermes-agent` running the agent *in* a
container, s6-supervised. This is distinct from the *terminal backend* mode (agent on
host, commands in a Docker sandbox) — ask which the user wants before planning.

## Core model
- Image is stateless; ALL user state lives in one bind mount: `-v ~/.hermes:/opt/data`
  (.env, config.yaml, skills, sessions, memories, profiles, cron, logs).
- Upgrade = `docker pull` + recreate. `hermes update` only applies to source installs;
  do not expect it in a container.
- Keep the default entrypoint — it dispatches through s6 `/init` which reaps orphaned
  children. If a compose override skips it, add `init: true` or zombies pile under PID 1.
- `docker exec` drops to the hermes user (uid 10000).
- Lazy extras (npx/uvx/pm) resolve under /opt/data (`HOME=/opt/data/home`), persist
  across `docker rm`, and re-resolve against the new image's lock on upgrade.
- Add `--shm-size=1g` for browser/Chromium tools.

## Network — the Linux dealbreaker
- `host.docker.internal` does NOT resolve on Linux by default. If Hermes must reach
  host loopback services (local model servers, MCP servers bound to 127.0.0.1), use
  `--network host`. Host networking keeps every existing `127.0.0.1:<port>` base_url
  working unchanged — no config rewrite.
- Consequence: published ports are ignored; the dashboard/webapp binds the host's
  0.0.0.0 → require an auth provider or bind to loopback (`HERMES_DASHBOARD_HOST`).
  A non-loopback unauthenticated dashboard fails closed.

## GPU / inference
- Hermes is a Python client; the image carries no CUDA runtime and serves no VRAM. Keep
  inference servers (vLLM, Ollama, ninfer, OVMS) on the host and reach them over host
  networking. GPU in the container is only needed to *colocate* a model server there:
  `deploy.resources.reservations.devices[{capabilities:[gpu]}]` (or CDI), plus `/dev/dri`
  for Intel Arc.
- A host-tuned build (e.g. V100 sm_70, SYCL/Arc) is easier to keep on the host than to
  reproduce inside the image.

## Ownership / permissions
- stage2 drops privileges to the hermes user (10000). Match the bind mount: set
  PUID/PGID (or HERMES_UID/HERMES_GID) to the host user's uid/gid so a host-owned
  `~/.hermes` is not chowned oddly. Do not make the whole data tree world-readable
  (it holds credentials).
- Hermes locks HERMES_HOME to 0700 outside containers; inside a container it leaves
  directory modes alone (force with HERMES_HOME_MODE if needed).

## Persistent-state caveats
- state.db uses WAL journaling — fine on a bare-metal bind mount (ext4). If the volume
  lives on a VM partition (virtiofs/9p), NFS or CIFS, WAL may break; prefer a native
  bind mount and never move the DB onto a network filesystem.
- Never run two gateways (native + container) against the same state.db concurrently —
  double writers corrupt the session store. Detach the native install during cutover.
- Profiles: run ALL profiles in ONE container; each gets a supervised s6 slot
  (gateway-default, gateway-<profile>) with auto-restart and rotated logs.
  `hermes profile create/delete` registers/removes slots without a rebuild. Only split
  containers if you need per-profile credential/resource isolation. A boot reconciler
  restarts only profiles that were running at shutdown.

## The real cost — filesystem loss
- Inside the container the agent sees only /opt/data and whatever is bind-mounted. Every
  absolute host path it used before (workspaces, ~/.ssh, ~/.local/bin scripts, custom
  binaries, gitconfig) silently stops existing. Catalogue these BEFORE cutover and mount
  them (`/opt/data/home/.ssh`, etc.). This dominates the migration effort — more than GPU.

## Migration approach
- Test off-network first on a throwaway volume (`-v $PWD/test:/opt/data`) to verify
  model/MCP reachability before touching the real `~/.hermes`. Verify `docker exec ...
  curl http://127.0.0.1:PORT/v1/models` for each local server.
- Keep the source install intact as rollback for days-to-weeks; the real volume is never
  modified destructively.
- Verify per profile after cutover: config, skills local, memories, cron firing from the
  container gateway, and a browser task.
