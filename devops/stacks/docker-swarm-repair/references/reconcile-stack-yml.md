# Reconciling a stack yml with live state

A stack deployed long ago drifts from its yml: `docker service update` edits the live spec and
never the file, so the yml stops being a redeployable description (wrong mounts, wrong
constraints, whole services missing). Fix the file from the live spec, not from memory of
what it used to say.

1. Dump every service spec in one call:

```bash
ssh arkantu@<manager> 'for s in $(docker service ls --format "{{.Name}}" | grep <stack>); do docker service inspect "$s"; done' > /tmp/svc.json
```

2. Diff the yml against that dump field by field — image, mounts (`source:target[:ro]`),
   placement constraints, published ports with `PublishMode`, and env **key sets** (values
   live in secrets; compare names).
   `python3 scripts/swarm-stack-drift-diff.py /tmp/svc.json <stack> <file>.yml` prints
   `OK`/`DIFF` per service and names services present on one side only — the case that
   matters most, because a service running live but absent from the yml disappears on the
   next deploy. Normalise whitespace in constraints before comparing:
   `inspect` stores `node.hostname==x` while a hand-written yml has `node.hostname == x`, and a
   naive compare invents drift.
3. Edit the file locally (`ssh 'cat <file>' > local`, patch it, `cat local | ssh 'cat > <file>'`),
   backing up the remote copy first. Leave out spec fields compose cannot express (e.g. a
   `Healthcheck.Test` injected by the image) instead of inventing a value.
4. Validate without deploying: `docker stack config -c <file>` exits non-zero on schema
   errors and renders the merged config — also the place to confirm a JSON-valued env var
   survived quoting.
5. **Do not `docker stack deploy` just to sync the file.** It recreates every service whose
   definition changed: downtime on a healthy stack for zero functional gain. The yml is the
   description for the next deploy; the live spec is already correct. Say that explicitly
   instead of ending with "deploy it when you want to consolidate" as if it were pending work.

