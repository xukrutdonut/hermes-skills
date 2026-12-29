# Bulk pulls from cloud APIs (OneDrive/Graph and similar)

Only needed when the source is a personal cloud drive enumerated through an API
(OneDrive via Graph, Google Drive, Dropbox) rather than a plain HTTP manifest.

## Measure the throughput envelope before choosing concurrency

Cloud CDNs (e.g. `*.mycdn.media.outlook.com`) are not "more streams = faster".
Probe it: open N concurrent GETs of distinct large files at N = 1, 2, 4, 6 and
record aggregate MB/s and the status codes. Typical shape: per-stream speed
falls as concurrency rises and 429s appear in a cascade above the limit; the
optimum is often 4-8 streams. Pick the N that maximises aggregate MB/s with
zero 429s, and note that a burst into the penalty zone costs more than the
concurrency wins.

## Throttle penalty boxes

Sustained bursts trip an account/IP penalty that outlives the burst: after it,
even a single stream drops to ~0.3 MB/s and `$batch` metadata calls start
returning 429 too. Distinguish the two symptoms — a slow single stream is a
penalty, 429s on a single stream are a hard block.

The recovery is time, not cleverness: stop all workers, wait (minutes to tens
of minutes), then re-probe at N=1 before resuming. Re-probing immediately just
refreshes the penalty, so back off in the downloader (`1.5 + random()*2.5 +
attempt` seconds per 429) instead of a global sleep, and make missing-URL
handling retry rather than drop.

## Never drop items whose download URL is missing

A `$batch` call that comes back throttled or partial returns fewer URLs than
requested. Code that iterates `for item in wave if item.id in urls` silently
skips those files forever — they will never appear in a resume because they
were never attempted. Always compute the missing id set, retry it 2-3 rounds
with increasing sleep, and write whatever is still missing to a file so the gap
is visible.

## Spend API calls only on work that is actually needed

Requesting download URLs for files already present is what triggers throttling.
Filter the wave by local existence + exact size *before* the `$batch` URL call,
so a resume over a mostly-complete mirror costs almost no API traffic.

## Never download into an sshfs/FUSE mount

FUSE-backed NAS mounts (sshfs with `idle-timeout`, CIFS, gvfs) fail under
concurrent writers: `.part` creation and rename intermittently return ENOENT
because the connection dropped and reconnected mid-write. Download to local
disk first, then `rsync -a --inplace` to the mount as a final step; sshfs is
fine for the copy-out, not for the transfer.

## Per-file cost dominates small files

For 51k images at ~700 KB the transfer is latency-bound, not bandwidth-bound:
aggregate speed stays under 1 MB/s even though the same connection does 3+ MB/s
on large files. Report an ETA from observed files/s, not from MB/s, and do not
raise worker count to fix it — that only re-enters the throttle zone.
