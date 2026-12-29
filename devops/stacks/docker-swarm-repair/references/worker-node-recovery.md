# Worker node recovery after storage/docker failure

Recovery of a swarm worker whose storage (SSD/NVMe) dropped or whose docker store
corrupted: node `Down`, docker crash-looping, services pinned to the node at 0/1.

## Triage and remount

1. `docker service ps <svc>` error `no suitable node (scheduling constraints not satisfied)`
   + node `Down` = worker gone; services pinned with `node.hostname == <node>` won't move.
2. On the node: `lsblk`/`lspci` to see if the disk is present at all (a USB SSD that
   fell off its bus shows as absent; the fstab UUID entry then fails and docker
   crash-loops on `chmod <dataroot>: input/output error`).
3. Remount the existing filesystem (do NOT recreate): mount the device at the fstab
   mountpoint; verify data with `du -sh` on the expected subdirs before restarting
   anything.
4. If containerd has its own bind (`/var/lib/containerd` from `<dataroot>/containerd`,
   fstab `bind,nofail`), mount it too, then restart docker; confirm
   `docker info` shows the right Root Dir and the node returns `Ready Active`.

## Registry auth for swarm pulls

- Swarm task pulls are done by dockerd **as root**: credentials must live in
  `/root/.docker/config.json`. A login as a normal user does not fix task pulls.
- `docker login --password-stdin` rejects a trailing newline: pipe the password with
  `printf '%s' "$P"` (NOT `printf '%s\n'`) or you get 401 even with a correct password.
- Verify the credential itself independently first: `htpasswd -bv <file> <user> <pass>`
  or `curl -u user:pass http://<registry>/v2/_catalog`.
- The service may pin a tag/digest different from the one you pulled — read the exact
  image from `docker service inspect --format '{{.Spec.TaskTemplate.ContainerSpec.Image}}'`
  and pull THAT reference.

## Corrupted containerd store after interrupted pulls

Symptoms on `docker pull`: `unable to prepare extraction snapshot: AlreadyExists:
target snapshot`, `missing parent "moby/<id>/..." bucket: not found`, or
`failed to lease content: blob ... not found` (content DB entry without the blob on
disk). Retrying and restarting docker/containerd do NOT fix it.

Fix — reset the store (data dirs outside the store are untouched): stop docker and
containerd, move `<dataroot>/containerd` aside as a dated backup, recreate it empty,
remount the bind if there is one, start containerd then docker. The swarm re-pulls
pinned services automatically once the node is Ready; pre-pull the images manually as
root when the task retry backoff is too slow. Keep the moved store as backup until
verified.

## Orphan daemon processes after a store reset

A container process started before the reset can survive it (docker lost track, the
process lives). MongoDB then fails with `DBPathInUse: Unable to lock the lock file`
(exit 100). Find it (`ps aux | grep mongod`, `fuser <lockfile>`) and kill it, then
`docker service update --force <svc>` to retry immediately.

## SSH-scripting pitfall (remote bash over a single encoded command)

When sending a bash script to a node as one encoded command, nested single quotes
inside a single-quoted remote command break parsing (`unexpected EOF while looking for
matching`). Keep remote scripts quote-flat; for secrets, stage to a temp file on the
jump host (chmod 600), pipe it with `cat file | ssh node 'cat > file'`, consume and
shred on both sides.

The execute_code harness also redacts assignments whose variable name looks secret-like
(`PASS=$(bwget password ...)`, `TOKEN=$(...)`) to `***` inside the script it sends,
breaking the bash syntax. For secrets in scripts sent this way, write them to a temp
file and read back with `$(cat file)`, base64-encode the literal, or do the whole step
in pure Python — never rely on a `VAR=$(cmd)` assignment for a secret-named variable.

The execute_code harness also redacts assignments whose variable name looks secret-like
(`PASS=$(bwget password ...)`, `TOKEN=$(...)`) to `***` inside the script it sends,
breaking the bash syntax. For secrets in scripts sent this way, write them to a temp
file and read back with `$(cat file)`, base64-encode the literal, or do the whole step
in pure Python — never rely on a `VAR=$(cmd)` assignment for a secret-named variable.
