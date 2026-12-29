# Removing Models from LM Studio (No CLI Delete Command)

LM Studio CLI (`lms`) has no `rm`, `delete`, or `remove` command for models.
To remove a model from LM Studio's index you must delete the physical files
and internal config files manually, then restart the daemon to trigger
reindexing.

## When to Use

- User asks to remove/delete a model from LM Studio
- A model is broken or doesn't work and needs to be cleaned up
- Models appear in `lms ls` or `/v1/models` that should no longer be served
- Removing models shared via LMLink that appear on remote container nodes

## Procedure

### 1. Identify where the model files live

LM Studio indexes GGUF files from its models directory. On the host:

```bash
# Host LM Studio models directory
find /home/arkantu/.lmstudio/models -name '*.gguf' | grep -i <model-name>

# Or search more broadly
find /home/arkantu -maxdepth 5 -name '*<model-name>*.gguf'
```

For containerized LM Studio (lms-amd-rx480 etc.), the models are typically
bind-mounted from the host, so the files are on the host filesystem.

### 2. Delete the .gguf files

```bash
rm -rf /path/to/model-directory/
```

### 3. Delete LM Studio internal config files

LM Studio stores per-model config in:
```
~/.lmstudio/.internal/user-concrete-model-default-config/<publisher>/<model-dir>/
```

Delete the entire directory for the model:
```bash
rm -rf ~/.lmstudio/.internal/user-concrete-model-default-config/<publisher>/<model-dir>/
```

Also check for config files under other publisher dirs (e.g. `google/` for
Google models like Gemma).

### 4. Delete configs from container volumes (if applicable)

If a container has its own LM Studio profile volume (e.g. `lms_amd_profile`),
the same config files exist there too:

```bash
docker exec <container> rm -rf /root/.lmstudio/.internal/user-concrete-model-default-config/<publisher>/<model-dir>/
```

### 5. Restart the host LM Studio daemon to reindex

The daemon caches the model index. A simple `restart` of the container is NOT
enough if the model is shared via LMLink from the host. You must restart the
host daemon:

```bash
lms server stop
lms server start
```

If the LM Studio desktop app (AppImage) is running, you may also need to
kill and relaunch it:

```bash
kill <main_pid>
# Wait for processes to die, then relaunch
~/LMstudio/LM-Studio-*.AppImage --no-sandbox &
```

### 6. Restart containerized LM Studio nodes

For each container that indexes models via LMLink from the host:

```bash
cd /path/to/lms-container-dir && docker compose restart <service>
```

Wait ~30-40s for LM Studio to initialize and reindex.

### 7. Verify removal

```bash
# Host: model should no longer appear
lms ls | grep -i <model-name>

# Container: model should no longer appear
docker exec <container> /root/.lmstudio/bin/lms ls | grep -i <model-name>

# API: model should no longer be served
docker exec <container> curl -s http://localhost:1234/v1/models | \
  python3 -c "import sys,json; d=json.load(sys.stdin); \
  ids=[m['id'] for m in d.get('data',[])]; \
  print([x for x in ids if '<model-name>' in x.lower()] or 'NONE')"
```

## LMLink Specifics

Models shared via LMLink from the host appear on container nodes with the
device name of the host GPU (e.g. `intel-arc-vulkan`). They are NOT stored
in the container -- they are indexed from the host via the LMLink connector.
Removing them requires:

1. Delete files + configs on the HOST (not the container)
2. Restart the HOST daemon (`lms server stop/start`)
3. Restart the CONTAINER to force LMLink reindex

Just deleting configs from the container without restarting the host daemon
has no effect -- the host still serves the old index via LMLink.

## Pitfalls

- **`lms rm` does not exist** -- The CLI has no model deletion command. All
  removal is manual file + config deletion.
- **Host daemon cache survives container restart** -- Restarting only the
  container does NOT clear the host's model index. Must restart host daemon.
- **Config files in multiple locations** -- Model configs can exist both on
  the host (`~/.lmstudio/.internal/...`) and in container profile volumes
  (`/root/.lmstudio/.internal/...`). Delete from both.
- **Spurious .bin files in model directories** -- OpenVINO IR files
  (`.openvino-ir/<model>/openvino_*.bin`) in shared model directories get
  indexed by LM Studio as separate "models" in `/v1/models`. These are not
  GGUF models and cannot be loaded -- they're artifacts from OpenVINO model
  directories that happen to be in the same mount. Ignore them or exclude
  the OpenVINO directory from the LM Studio models mount.