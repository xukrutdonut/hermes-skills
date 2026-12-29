# Repairing a real gfid split-brain (replica 2 + arbiter)

With two data bricks there is no majority, so a broken entry never self-heals. Confirm the symptom set before touching anything — all of these together mean broken, not pending:

- `gluster volume heal <vol> info` lists the same path cycle after cycle.
- Reading **or** `rm`-ing the file through the mount returns `Input/output error`.
- `ls` on one brick says "No such file or directory" while the peer brick holds the file with real content.
- `glustershd.log` repeats `Gfid mismatch detected for <gfid:PARENT>/name` and `No majority to resolve gfid split-brain`.

Why the mount cannot fix it: the client refuses both read and unlink on that entry, so `rm -f` via the mount fails with EIO. Repair has to start on the brick.

## Procedure

1. Inspect the brick that still has the content:

       getfattr -d -m . -e hex --absolute-names <brick>/<path>

   `trusted.gfid` and `trusted.gfid2path` are the useful ones; the AFR values only tell you which peer index is pending.

2. Back up the content from the brick — the mount cannot be read:

       cp -a <brick>/<path> /root/<name>.bak
       md5sum /root/<name>.bak    # with sudo: the copy is root-owned

   A plain `md5sum` on a `sudo cp` result fails with `Permission denied`; run the checksum with the same sudo you copied with.

3. Delete the entry **on the brick**, never through the mount:

       rm -v <brick>/<path>

   The peer brick immediately surfaces its dangling name as a 0-byte file. That is expected and is the point where the namespace becomes consistent-but-empty.

4. Rewrite the content through the client mount so both bricks get one fresh, common gfid:

       cat /root/<name>.bak > <mount>/<path>
       chown <owner>:<group> <mount>/<path>
       chmod <mode> <mount>/<path>
       sync

   Files created this way land as `root:root` with the writer's umask — always restore owner and mode.

5. Verify parity on both bricks: identical size, identical md5, identical `trusted.gfid`, and a clean read through the mount.

6. Clear the stale index entry. `heal info` may still list the OLD gfid although no namespace name points at it:

       ls -la <brick>/.glusterfs/<xx>/<yy>/<old-gfid>
       stat -c '%i %h' <brick>/.glusterfs/<xx>/<yy>/<old-gfid>
       find <brick> -xdev -inum <inode> -not -path '*/.glusterfs/*'

   `nlinks = 1` plus an empty `find` result means an orphan hardlink is holding the index entry alive. `mv` it to `/root/` (do not `rm`) so it can be restored.

7. `gluster volume heal <vol>` (no arguments) launches an index self-heal cycle. Wait 60-90 s, then re-check.

## Exit criteria

`Number of entries: 0` on **every** brick including the arbiter, and the file readable through the mount with the expected md5.

Do not use exact file-count parity between bricks as the gate when the workload creates and deletes temp files (download clients, caches): counts move for legitimate reasons and chasing them makes a finished heal look broken. Bytes and `heal info` entries are the real signals.

Never run `gluster volume heal <vol> full` to chase a single file — a full crawl re-walks every inode and hammers the bricks that are already the bottleneck.
