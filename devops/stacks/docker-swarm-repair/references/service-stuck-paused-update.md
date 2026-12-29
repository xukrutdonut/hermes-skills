# Service stuck at 0/1 with a paused update

Real case: `security-stack-rpi3b_portainer` sat at replicas 0/1 for two days.
Task log said:

    failed opening store | error="input/output error"

because Portainer's boltdb lived on a GlusterFS bind mount whose backing disk had
dropped off the bus on another node.

## The trap

`docker service inspect --pretty <svc>` showed:

    UpdateStatus:
     State: paused
     Message: update paused due to failure or early termination of task ...
    UpdateConfig:
     Failure action: pause

With `--update-failure-action pause` (the default when the service is created
without an explicit action), ONE failed rollout leaves the service's update
paused. **Swarm then stops recreating the task entirely**, so replicas stay at
0/1 forever even after the underlying cause is fixed. Restarting dockerd,
waiting, or `docker service ps` all change nothing. This is the single most
confusing part of the symptom: the service looks like a restart-loop failure but
is actually an orchestrator that has given up.

## The fix

    docker service update --force --update-failure-action continue <svc>

- `--force` re-triggers the rollout.
- `--update-failure-action continue` stops it from pausing again if a task fails
  a second time (otherwise you re-create the same trap).

## Diagnostic sequence that mattered

1. `docker service ps <svc> --no-trunc` -> task Failed with exit code; then
   `docker service inspect <svc> --pretty` -> reveals `UpdateStatus: paused`.
2. **Confirm the cause is external before forcing.** Run the same image manually
   on the target node with the same bind mount:

       docker run -d --name ptr-test -v /mnt/swarm-gluster/portainer/data:/data -p 9100:9000 portainer/portainer-ce:latest --tlsskipverify
       sleep 10; docker logs ptr-test | tail -15
       docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}}' ptr-test

   Here it started cleanly -> the filesystem was already healthy -> the only
   thing blocking recovery was the paused update. Always `docker rm -f` the probe.
3. Force the update, then verify against reality, not just the orchestrator:
   `docker service ls` (1/1) AND `curl -s -o /dev/null -w '%{http_code}' http://<host>:<port>/`.
4. Check the port you are probing is actually published:
   `docker service inspect <svc> --format '{{json .Endpoint.Ports}}'`. Publishing
   only 9000 means 9443 will never answer - that is not a fault.

## Related: EIO from an app whose data lives on a network FS

The `input/output error` came from the app opening its DB (boltdb mmaps + flocks),
not from the app being broken. When an app on a network filesystem (Gluster/NFS)
fails with EIO on open:

- plain reads from the mount may still work (`dd`, `cp`, `mmap` all fine in a
  throwaway container) because a degraded GlusterFS replica still serves data;
- the real cause was the backing brick's disk dying on a different node -
  diagnose the storage host, do not chase the application.