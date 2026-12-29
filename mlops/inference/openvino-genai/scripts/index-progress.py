#!/usr/bin/env python3
"""Progress, rate and ETA for a Chroma-backed semantic index.

Reads chroma.sqlite3 directly (stdlib only, no chromadb import), so it works while an
indexer holds the collection open -- and it is the ground truth when the client's own
progress counter freezes while chunks keep landing.

    python3 index-progress.py                      # default zotero-mcp store
    python3 index-progress.py /path/chroma.sqlite3 --items 5448 --interval 180

--items is the library size (documents to index) used for coverage and ETA.
--interval takes a second sample after N seconds and reports the rate.
"""
import argparse
import os
import sqlite3
import sys
import time


def sample(db):
    uri = "file:%s?mode=ro" % db
    con = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        chunks = con.execute("select count(*) from embeddings").fetchone()[0]
        items = con.execute(
            "select count(distinct string_value) from embedding_metadata "
            "where key='item_key'"
        ).fetchone()[0]
    finally:
        con.close()
    return chunks, items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "db",
        nargs="?",
        default="~/.config/zotero-mcp/chroma_db/chroma.sqlite3",
        help="path to chroma.sqlite3",
    )
    ap.add_argument("--items", type=int, default=0, help="library size for coverage/ETA")
    ap.add_argument(
        "--interval",
        type=float,
        default=0,
        help="seconds to wait before the second sample (0 = single reading)",
    )
    args = ap.parse_args()
    db = os.path.expanduser(args.db)
    if not os.path.exists(db):
        sys.exit("no such store: %s" % db)

    chunks0, items0 = sample(db)
    line = "chunks=%d items=%d" % (chunks0, items0)
    if args.items:
        line += " coverage=%.1f%%" % (100.0 * items0 / args.items)
    print(line)

    if args.interval > 0:
        t0 = time.time()
        time.sleep(args.interval)
        dt = time.time() - t0
        chunks1, items1 = sample(db)
        dc, di = chunks1 - chunks0, items1 - items0
        print(
            "+%.1f chunks/s  +%.1f items/min  (now chunks=%d items=%d)"
            % (dc / dt, di / (dt / 60.0), chunks1, items1)
        )
        if chunks1 == chunks0:
            print("WARNING: no chunk growth in %.0fs -- check the indexer" % dt)
        elif args.items and di > 0:
            remaining = args.items - items1
            print("ETA %.1f h (%d items left)" % (remaining / (di / (dt / 60.0)) / 60.0, remaining))


if __name__ == "__main__":
    main()
