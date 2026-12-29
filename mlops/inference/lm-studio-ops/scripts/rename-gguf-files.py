#!/usr/bin/env python3
"""Rename LM Studio GGUF files so GUI/lms ls display names carry quant + tok/s.

LM Studio derives DISPLAY names from file names (not general.name metadata, not
model-index-cache.json displayName). modelKey comes from the directory, so API
keys stay valid after renaming files.

Usage: quit LM Studio first, edit RENAMES below, run, then relaunch.
"""
import glob, os

ROOT = os.path.expanduser('~/.lmstudio/models')
RENAMES = {  # dir name (under ROOT/local, ROOT, or ROOT/lmstudio-community) -> (base, 'short-long' tps)
    'Llama-3.2-1B-Instruct': ('Llama-3.2-1B-IQ4_XS', '26.7-23.6'),
    # add/adjust entries as needed
}

def dir_for(name):
    for cand in (os.path.join(ROOT, 'local', name), os.path.join(ROOT, name),
                 os.path.join(ROOT, 'lmstudio-community', name)):
        if os.path.isdir(cand):
            return cand
    raise SystemExit(f'model dir not found: {name}')

for d, (base, tps) in RENAMES.items():
    dirp = dir_for(d)
    for f in sorted(glob.glob(os.path.join(dirp, '*'))):
        b = os.path.basename(f)
        if b.endswith('.tmp-rename'):
            if os.path.exists(os.path.join(dirp, d + '.gguf')):
                os.unlink(f)
            continue
        ext = os.path.splitext(f)[1]
        new = os.path.join(dirp, f'{base}_Vulkan-{tps}tps{ext}')
        if f == new:
            continue
        os.replace(f, new)
        print(f'{b} -> {os.path.basename(new)}')
