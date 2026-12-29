# Swarm Quorum Loss

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Symptom: `docker service ls`, `docker node ls`, `docker stack ls` all fail on the manager with:

```
Error response from daemon: rpc error: code = Unknown desc = The swarm does not have a leader.
It's possible that too many managers are online. Make sure more than half of the managers are online.
```

App-level symptoms follow — most confusingly, **a login/auth failure**: Authelia, NPM or any swarm-hosted service stops accepting even correct credentials, because with no leader their managed containers aren't served. Treat any such failure reported alongside/shortly after swarm trouble as cluster-down until proven otherwise.

### 1. Map the real managers (docker node ls is useless here)

`docker node ls` dies with the same error, so it can't list who the managers are. On a manager, the Raft peer list gives the manager addresses:

```bash
sudo cat /var/lib/docker/swarm/state.json        # JSON array: node_id + addr per manager
sudo journalctl -u docker | grep 'sent MsgVote'  # node IDs it is asking votes from (its peer managers)
```

The extra managers are the peer addrs. This is how you learn e.g. rpi3b swarm has managers .101/.102/.104 and only .103 is a worker.

### 2. Check each manager node's Docker daemon separately

"Manager X is down" is per-node. On each manager addr:

```bash
pgrep -a dockerd                                  # is the daemon running at all?
ls -la /var/run/docker.sock                       # mtime days old => daemon never restarted
journalctl -u docker --no-pager -n 30             # last 'sent MsgVote' / candidate spin
systemctl is-active docker                        # may fail 'Failed to connect to system scope bus' on DietPi/no-DBUS hosts — see pitfall
```

A daemon can be deeply dead while the host uptime is days (no old reboot to blame) — the socket mtime tells the real story.

**A dead daemon that FAILS on start (not merely absent) is often a read-only rootfs, not a broken dockerd.** If "Cannot connect to the Docker daemon" persists after a restart and `journalctl -u docker` shows `chmod /var/lib/docker: read-only file system`, check the root mount: `mount | grep ' / '` — a `ro` root ext4 means ext4 could not replay the orphan inode list after a dirty shutdown (`dmesg | grep -i "orphan\|rdwr"` shows `Couldn't remount RDWR because of unprocessed orphan inode list`). This is the real reason the dockerd start fails; the daemon itself is fine. See the pitfall below on the `fastboot` fix.

### 3. Restore quorum by reviving a dead manager (preferred) vs force-new-cluster

- **Preferred — restart the missing manager's dockerd**: if one of the other managers just has a dead Docker daemon, bring it back (`systemctl start docker` or `docker.service` restart; on no-DBUS hosts use `sudo /etc/init.d/docker start` or re-run dockerd) so it rejoins the Raft. Once 2-of-3 (or majority) managers answer, the raft elects a leader and the whole swarm comes back with zero rebuild — services, stacks and networks intact. This is the no-data-loss path.
- **Fallback — `docker swarm init --force-new-cluster` on the surviving manager**: rebuilds the swarm around that single manager, disbanding the others. Recovers Authelia/NPM etc. but discards the cluster topology and any raft-held service definitions, and may need stacks re-deployed from `~/produccion/`. More invasive; only reach for it when quorum cannot be restored by reviving a manager.

Confirm with the user before either action — this is the heart of the security/proxy stack. Prefer option 1 and explain it's reversible, so the user can approve low-risk first.

### 4. Verify

Once the leader is elected: `docker node ls` shows a `Leader *` and majority `Reachable`; `docker service ls` lists the stacks again; the auth/login endpoint answers correctly.

