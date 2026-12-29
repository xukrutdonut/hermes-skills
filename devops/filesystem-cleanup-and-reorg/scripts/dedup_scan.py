#!/usr/bin/env python3
"""Size+hash duplicate scan over one or more roots.

Usage: dedup_scan.py ROOT [ROOT ...] [--json out.json] [--min-bytes N]

Groups files by size, then hashes only same-size candidates (cheap on big trees).
Excludes VCS, caches, venvs, container volumes, VM images and model weights:
they are identical by design and drown the report in noise.
"""
import argparse
import hashlib
import json
import os
import sys

EXCLUDE_DIRS = {
    '.git', '.hg', '.svn', 'node_modules', '__pycache__', '.venv', 'venv', 'env',
    '.pytest_cache', '.mypy_cache', '.ruff_cache', '.cache', '.next', '.nuxt',
    'site-packages', 'dist', 'build', '.Trash', 'volumes', 'models', 'modelos',
    'checkpoints', '.tox', 'target', '.gradle', '.terraform',
}
EXCLUDE_EXT = {
    '.img', '.qcow2', '.iso', '.vdi', '.vmdk', '.raw', '.vhd',
    '.gguf', '.safetensors', '.pt', '.pth', '.onnx', '.ort', '.blob',
    '.sqlite-wal', '.sqlite-shm', '.pyc', '.so', '.a', '.o',
}


def hash_file(path, chunk=1 << 20):
    h = hashlib.sha1()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(chunk), b''):
            h.update(block)
    return h.hexdigest()


def walk(root, min_bytes):
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for name in filenames:
            if os.path.splitext(name)[1].lower() in EXCLUDE_EXT:
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size >= min_bytes:
                yield size, path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('roots', nargs='+')
    ap.add_argument('--json', default='dedup_groups.json')
    ap.add_argument('--min-bytes', type=int, default=1024)
    args = ap.parse_args()

    by_size = {}
    total = 0
    for root in args.roots:
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            sys.exit(f'not a directory: {root}')
        for size, path in walk(root, args.min_bytes):
            by_size.setdefault(size, []).append(path)
            total += 1

    groups = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash = {}
        for path in paths:
            try:
                by_hash.setdefault(hash_file(path), []).append(path)
            except OSError:
                continue
        for digest, dupes in by_hash.items():
            if len(dupes) > 1:
                groups.append({'hash': digest, 'size': size, 'paths': sorted(dupes)})

    groups.sort(key=lambda g: g['size'] * (len(g['paths']) - 1), reverse=True)
    wasted = sum(g['size'] * (len(g['paths']) - 1) for g in groups)
    with open(args.json, 'w') as fh:
        json.dump({'roots': args.roots, 'files_scanned': total,
                   'groups': groups, 'wasted_bytes': wasted}, fh, indent=1)
    print(f'files={total} groups={len(groups)} wasted_GB={wasted / 1e9:.2f} -> {args.json}')


if __name__ == '__main__':
    main()
