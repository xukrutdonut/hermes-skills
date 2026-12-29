# Renaming a Service (recreate, not rename)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Swarm cannot rename a service: create the new name, then remove the old one. The
name operators see is the **service** name; container names are always generated
(`<service>.1.<taskid>` for `service create`, `<stack>_<service>.1.<taskid>` for
stack deploys) and cannot be set — so "rename the container to X" means "rename
the service to X". Operators write those generated names with hyphens
(`moodle-studio-studio` for `moodle-studio_studio`), so map underscores↔hyphens
and match `<stack>_<service>` before sweeping every node for the literal string.
Confirm which object the user means (and whether a standalone compose container
already carries the target name) before touching anything.

1. **Back up the spec** (rollback material): `docker service inspect <old> > ~/produccion/archive/<old>-spec-<date>.json`.
2. **Validate the create command BEFORE removing the old service.** An ingress
   published port can only be held by one service, so the old service must go
   first — which turns any typo into live downtime. Dry-run the exact
   `docker service create` against a throwaway name on a throwaway port, fix the
   flags, remove the dummy, then swap.
3. Recreate with the identical spec: image, env, bind mounts, published
   port/mode, placement constraint, memory limit, restart policy, stop grace
   period, healthcheck.
4. Remove the old service, wait for it to disappear
   (`docker service ls --filter name=<old>` empty) plus ~4s for the port to
   release, then create. With `set -e` in a script, a failure here leaves you
   with nothing running until the flag error is fixed.
5. **Cleanup**: a stack with zero services drops out of `docker stack ls`, but
   its overlay network `<stack>_<service>` survives — `docker network rm` it. If
   the new service is not meant to be a stack, give it a dedicated overlay
   (`docker network create -d overlay --attachable <name>`) so no stack teardown
   ever fights over the network.
6. Keep it reproducible: `create-service.sh` + a short README in
   `~/produccion/<new-name>/` on the manager, old yml/spec under
   `~/produccion/archive/`.
7. Verify: `docker service ls` shows `1/1`, the node's `docker ps` shows
   `<new>.1.<taskid> (healthy)`, the published port answers with the app's health
   endpoint, and `docker service ps <old>` returns "no such service".

Pitfalls:

- **`docker service create` has no `--image` flag** — the image is a positional
  argument at the end of the command. Swarm create flags differ from
  `docker run`/compose flags, and a bad flag aborts before anything is created;
  order the script validate → remove old → create.
- **Nested quotes in `--health-cmd`**: don't fight SSH quoting, pipe a script —
  `ssh user@host 'bash -s' < script.sh`.
- **Search all nodes for the target name first**: `docker ps -a` on the worker
  may already run a standalone compose container with that `container_name`. It
  does not collide at the API level (generated swarm names), but two deployments
  of the same app on one node with near-identical names and adjacent ports is a
  trap — flag it to the user instead of silently producing it.

