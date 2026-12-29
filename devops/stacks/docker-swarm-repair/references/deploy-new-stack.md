# Deploying a New Stack (procedure)

1. **Check node placement and free port**: `docker node ls` for manager/worker state; `sudo ss -tlnp | grep -E ":<port>\b"` on the target node for the port. Pick ports outside the ranges already used by existing stacks.
2. **Create the data directory on host storage with sudo**: `/mnt/ssd-fast` (and other `/mnt/*` roots) is root-owned on the swarm nodes — plain `mkdir` fails with Permission denied. `sudo mkdir -p <dir>/{data,plugins}` and `sudo chown -R <container-uid>:<container-uid> <dir>` (33:33 for www-data-based images) so the container can write SQLite/volumes.
3. **Write the compose file somewhere writable**: the node's `~/produccion` and other home paths may be dangling symlinks or root-owned. Write the yml to `/tmp` on the remote node, deploy with `docker stack deploy -c /tmp/<name>.yml <name>`, then copy the final yml into its durable home so the reference exists.
4. **Pin placement**: for node-local bind mounts add a `deploy.placement.constraints: node.role == manager` (or a hostname constraint) so the service always lands on the node that owns the bind mount.
5. **Revive a saved yml only after checking its mount sources.** A stack file saved months ago encodes that day's storage topology. Before deploying, verify every source exists on the node the constraint pins it to:

```bash
ssh user@<nfs-host> 'exportfs -s'                                  # exports actually served now
ssh user@<target-node> 'ls -ld <source>; mount | grep -E "gv0|gv1"'  # gluster/overlay mounts present
```

- A named volume with `driver_opts` NFS that names a path the NAS no longer exports fails at task start, not at `docker stack deploy` — the yml looks valid and the service just never converges. Replace it with a bind mount on the storage layer that exists today (gluster `/mnt/gv1/...`) and keep placement on a node that has that mount.
- The mounted directory may not have the layout the yml implies (e.g. `.../<app>/assets` when the real files sit one level up in `.../<app>`). `ls` the target and mount the directory that actually holds the app's files.
- Restore the app config from the saved repo copy, then verify what the container SERVES, not what you copied: `curl -s http://<node>:<port>/assets/config.yml | md5sum` must equal `md5sum` of the saved file. A config that exists but is 0 bytes was wiped, not "empty by design" — restore it and keep the empty one renamed as evidence.
- Homer-specific asset/config pitfalls: see `references/npm-homer-config-drift.md`.

6. **Verify**: wait ~30s, then `docker stack ps <name>` for Running (not just created), and `curl -s -o /dev/null -w "%{http_code}" http://localhost:<port>/` from the node — a 302 redirect to the login page counts as up. Then test the app's API endpoint (it should return 401 Unauthorized pre-auth, not a connection error).

- **Check symlinks before writing through them**: on the swarm nodes, home-dir symlinks copied from another host's template may dangle (target disk not mounted on that node). Before `mkdir`/`cat >` through `~/path`, test it: `for l in $(find ~ -maxdepth 1 -type l); do [ -e "$l" ] || echo "ROTO: $l -> $(readlink $l)"; done`. The mkdir error shows the failing ancestor path, not the symlink — read it to find the real culprit. Removing dangling symlinks (no real data behind them) is the fix; re-pointing only makes sense if the target genuinely exists elsewhere and is reachable.
- **`mkdir -p` on an existing path can still fail**: `File exists` / `Permission denied` on a path that "should exist" usually means a dangling symlink or a root-owned parent — check `ls -ld` on each path component before assuming the command is wrong.

