"""Comprueba integridad de los fasta de seqrepo que usa dotty (GRCh37 + GRCh38).

Uso (dentro del contenedor dotty, que es quien tiene seqrepo montado):
    docker cp scripts/seqrepo-integrity-check.py reev-dotty:/tmp/
    docker exec -d reev-dotty sh -c 'python /tmp/seqrepo-integrity-check.py > /tmp/seqrepo-check.log 2>&1'
    docker exec reev-dotty cat /tmp/seqrepo-check.log   # ~30 min sobre sshfs

Un cromosoma "ROTO tras N Mbp: BadGzipFile CRC check failed" significa fichero .fa.bgz
incompleto: hay que volver a descargarlo. Regenerar .gzi/.fai NO lo arregla y pysam lo
reporta como `error when opening file ... No such file or directory`, que engaña.
"""
import gzip
import os
import sqlite3

ALIASES = "/data/dotty/seqrepo/aliases.sqlite3"
ROOT = "/data/dotty/seqrepo/sequences"
SQ = os.path.join(ROOT, "db.sqlite3")

# Accessions RefSeq de cromosoma (namespace 'NCBI' en seqalias, no 'RefSeq').
BUILDS = {
    "GRCh37": [f"NC_{i:06d}.10" for i in range(1, 23)] + ["NC_000023.10", "NC_000024.9", "NC_012920.1"],
    "GRCh38": [f"NC_{i:06d}.11" for i in range(1, 23)] + ["NC_000023.11", "NC_000024.10", "NC_012920.1"],
}


def relpath_for(acc, al, sq):
    row = al.execute(
        "select seq_id from seqalias where alias=? and namespace='NCBI' limit 1", (acc,)
    ).fetchone()
    if not row:
        return None
    rp = sq.execute("select relpath from seqinfo where seq_id=?", (row[0],)).fetchone()
    return rp[0] if rp else None


def check(path):
    """Descomprime el fichero entero: el CRC solo se valida al llegar al final."""
    n = 0
    try:
        with gzip.open(path, "rb") as f:
            while True:
                b = f.read(1 << 22)
                if not b:
                    break
                n += len(b)
    except Exception as e:  # noqa: BLE001
        return False, n, f"{type(e).__name__}: {e}"
    return True, n, ""


def main():
    al = sqlite3.connect(ALIASES)
    sq = sqlite3.connect(SQ)
    failed = []
    for build, accs in BUILDS.items():
        for acc in accs:
            rp = relpath_for(acc, al, sq)
            if rp is None:
                print(f"{build} {acc} SIN ALIAS", flush=True)
                failed.append((build, acc, "sin alias"))
                continue
            path = os.path.join(ROOT, rp)
            if not os.path.exists(path):
                print(f"{build} {acc} AUSENTE {rp}", flush=True)
                failed.append((build, acc, "ausente"))
                continue
            ok, n, err = check(path)
            print(f"{build} {acc} " + ("OK" if ok else f"ROTO tras {n/1e6:.0f} Mbp: {err[:80]}"), flush=True)
            if not ok:
                failed.append((build, acc, err[:120]))
    print("\n=== RESUMEN ===", flush=True)
    print(f"cromosomas con problema: {len(failed)}", flush=True)
    for build, acc, err in failed:
        print(f"  {build} {acc}: {err}", flush=True)


main()
