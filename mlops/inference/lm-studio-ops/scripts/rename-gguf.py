#!/usr/bin/env python3
"""Rename LM Studio GGUF display names (general.name) in place, atomically.

Edit the RENAMES table below: directory name under ~/.lmstudio/models ->
(display name, "short/long" tok/s). Requires gguf-new-metadata; point
GGUF_NEW_METADATA at the venv binary.

Run AFTER unloading any affected model (lms unload <key>; no -y flag exists).
"""
import os, subprocess, glob

GGUF_NEW_METADATA = "gguf-new-metadata"
RENAMES = {
    # "<containing dir name>": ("display base", "corto/largo tok/s"),
}
ROOT = os.path.expanduser("~/.lmstudio/models")

allg = glob.glob(os.path.join(ROOT, "**", "*.gguf"), recursive=True)
by_dir = {}
for g in allg:
    by_dir.setdefault(os.path.basename(os.path.dirname(g)), []).append(g)

missing = [d for d in RENAMES if d not in by_dir]
assert not missing, f"dirs not found: {missing}"

for d, (disp, tps) in RENAMES.items():
    for src in sorted(by_dir[d]):
        new_name = f"{disp} | {tps} t/s (corto/largo)"
        tmp = src + ".tmp-rename"
        r = subprocess.run([GGUF_NEW_METADATA, "--general-name", new_name, src, tmp],
                           capture_output=True, text=True)
        assert r.returncode == 0, f"{d}: {r.stderr[-500:]}"
        # gguf-dump truncates long strings; verify raw header bytes instead
        with open(tmp, "rb") as f:
            assert new_name.encode() in f.read(1024 * 1024), f"{d}: verify failed"
        os.replace(tmp, src)
        print(f"OK {os.path.basename(src)} -> {new_name}", flush=True)
print("DONE")
