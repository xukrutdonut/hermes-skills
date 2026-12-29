# Triage: pi slow vs hung vs looping — read the session file first

The session `.jsonl` under `~/.pi/agent/sessions/<project-slug>/` is appended
live and is the source of truth. The GUI/TUI is a view that can freeze while
the agent already finished. Triage in this order; restart nothing before step 1.

## 0. Locate the live session

```
ls -t ~/.pi/agent/sessions/*/*.jsonl | grep -v lease | head -3   # newest first
stat -c '%y %n' <file>                                            # mtime = last write (LOCAL time)
```

Pitfall: timestamps INSIDE the jsonl are UTC; mtime is local. A file whose mtime
is "now" but whose last internal timestamp reads an hour "older" is live, not
stale — convert before computing inactivity.

## 1. Did the turn finish?

Read the last lines of the session file and classify the final event:

- final line = assistant message with complete text → **turn finished**. If the
  UI shows a spinner or nothing, the GUI froze after the write. Fix: check
  leaked children (§4), restart the GUI app; reopen the session — the answer is
  on disk and complete.
- final line = toolCall/tool_use with no matching toolResult → the agent loop
  is waiting on a tool that never returned → leaked/stuck child (§4).
- final line = user message with nothing after → the request never reached the
  model or the loop died before the first generation; check the app process and
  the model server health endpoint.

Condensed tail reader (works for any session file):

```python
import json
lines = open('<session>.jsonl', encoding='utf8', errors='ignore').readlines()
for l in lines[-6:]:
    d = json.loads(l); m = d.get('message', {}) if isinstance(d.get('message'), dict) else {}
    ct = m.get('content'); desc = ''
    if isinstance(ct, list):
        for x in ct:
            if isinstance(x, dict):
                t = x.get('type')
                if t == 'text': desc += 'TXT: ' + x.get('text', '')[:120]
                elif t in ('toolCall', 'tool_use'): desc += 'CALL: ' + str(x.get('name', ''))
                elif t in ('toolResult', 'tool_result'): desc += 'RESULT'
    elif isinstance(ct, str): desc = ct[:120]
    print(d.get('timestamp', '')[:19], d.get('type'), m.get('role', ''), desc)
```

Verify the final message is COMPLETE (ends with proper punctuation, not
mid-table): a truncated last message means the generation stream died mid-write;
rewriting or resending beats waiting.

## 2. Slow or frozen? (activity histogram + latency pairs)

Per-minute event counts show whether the session is active, trickling, or dead;
user→assistant pairs give the real perceived latency per turn:

```python
from collections import Counter
import json
hrs = Counter()
for l in open(f, encoding='utf8', errors='ignore'):
    try: ts = json.loads(l).get('timestamp', '')
    except: continue
    if ts: hrs[ts[11:16]] += 1          # HH:MM buckets (UTC)
# latency: for each user message, seconds until the next assistant message
```

- Activity present, tool calls ~1 s apart → healthy. The complaint probably
  refers to an earlier window: cold cache (§3) or the diagnosing agent's own
  load (§3).
- No events for minutes + GPU idle + server health OK → frozen loop or waiting
  child (§4).

## 3. Slow? Check cache health before blaming anything

On the recent assistant messages read `usage`: `{input, output, cacheRead}`.

- **Warm/healthy**: `cacheRead` ≈ whole context, `input` tiny (only new tokens
  are billed to prefill).
- **Collapsed**: large `input`, small `cacheRead` on every turn → the
  exact-prefix cache was invalidated (prompt changed, skills list changed, app
  restarted). Every turn pays full prefill until the cache re-warms; the first
  message after a restart is always the slowest. Transient — verify with two
  consecutive identical probes: run 2 should be fast with `cacheRead` back up.
- **Contention**: if another agent (Hermes) runs on the SAME single-slot model
  server as this pi (`--models-max 1`), its generations queue with this pi's.
  A probe-storm from the diagnosing agent IS the slowness — measure lightly,
  or time the server directly (tiny `max_tokens` completion) and compare with
  the agent's end-to-end turn to separate server from agent.

Baseline order: direct server completion (<1 s for tiny prompts) → one warm
agent probe end-to-end (`pi --mode json -p "OK" < /dev/null`, timed) → only
then config.

## 4. Hung? Look for leaked tool children

Tool processes can outlive the turn that spawned them (the timeout returned to
the model, the child was not killed):

```
ps --forest -o pid,ppid,stat,etime,args -g $(ps -o sgid= -p <app-pid> | tr -d ' ')
ps -eo pid,ppid,stat,etime,args | grep -E 'ssh |docker |curl ' | grep -v grep
```

A child with minutes of `etime` whose parent is the pi app = leak. Kill it, then
restart the GUI app; sessions reopen from disk, nothing is lost.

Note: killing an `ssh host docker service update ...` client does NOT cancel
the server-side operation — check the service state (`docker service ls`)
before re-running, or you get a duplicate/stuck update.

## 5. Anti-loop false positives

If the anti-loop extension is installed, grep the session for its block marker
before blaming the model:

```
grep -c 'ANTIBUCLE' <session>.jsonl
```

Legitimate repeated status checks (deploy waits, `docker service ls` polling)
can trip the per-session counter; a blocked call reads as the agent stalling or
repeating itself. If false positives appear in real work, raise the per-session
threshold or whitelist read-only status commands — do not remove the extension:
prompt-level anti-loop rules are ignored by small models mid-loop, the
extension is the only enforcement that works.
