#!/usr/bin/env python3
"""Arnés de una entrada del reviewer editorial (neuropediatoolkit .105).

Captura SIEMPRE la propuesta en memoria y solo escribe en WordPress si
HARNESS_SAVE=1. Imprime las referencias con su contenido real, la salida CRUDO
 del modelo antes de `sanitize_citations` y el acordeón medido.

Uso (contenedor desechable con el env real del servicio):

  CID=$(docker ps -q -f name=wp-editorial_reviewer | head -1)
  docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' $CID \
    | grep -E '^[A-Z_][A-Z0-9_]*=' | grep -vE '^(PATH|HOME|HOSTNAME|LANG)=' \
    > /tmp/rev_env.txt && chmod 600 /tmp/rev_env.txt
  docker run --rm --network host -e PYTHONPATH=/app -e HARNESS_PID=7315 \
    --env-file /tmp/rev_env.txt -v $PWD/harness_post.py:/h.py:ro \
    -v /tmp/hout:/out -v /tmp/hdata:/data <imagen-reviewer> python -u /h.py
  rm -f /tmp/rev_env.txt            # lleva credenciales de Hostinger

Nota: Python 3.11 en la imagen -> nada de backslashes dentro de las expresiones
de un f-string (SyntaxError).
"""
import os
import re
import sys

import editorial_reviewer as R

PID = int(os.environ.get("HARNESS_PID", "0") or 0)
SAVE = os.environ.get("HARNESS_SAVE", "").strip().lower() in ("1", "true", "yes")
OUT = os.environ.get("HARNESS_OUT", "/out")

cap = {}

# --- spy del saneado: distingue «el modelo no citó» de «se borraron las citas»
_orig_sanitize = R.sanitize_citations


def spy_sanitize(content, n_refs):
    cap["pre"] = content
    cap["n_refs"] = n_refs
    out, cited = _orig_sanitize(content, n_refs)
    cap["post"] = out
    cap["cited"] = sorted(cited)
    return out, cited


R.sanitize_citations = spy_sanitize

# --- spy del guardado: registra siempre, escribe solo si HARNESS_SAVE=1
_orig_save = R.save_editorial_revision_proposal


def spy_save(post_id, data, refs):
    cap["content"] = data.get("rewritten_content", "") or ""
    cap["summary"] = data.get("changes_summary", "")
    cap["refs"] = refs or []
    if SAVE:
        return _orig_save(post_id, data, refs)
    print("\n=== DRY: nada escrito en WordPress ===", flush=True)
    return True


R.save_editorial_revision_proposal = spy_save

if not PID:
    sys.exit("HARNESS_PID requerido")

p = R.fetch_post_by_id(PID)
if not p:
    sys.exit("post %d no encontrado" % PID)

n_zp = len(re.findall(r"\[zotpress", p["content"]))
print("#%d %r | has_zotpress=%s | shortcodes_zotpress=%d | %d chars" % (
    p["id"], p["title"][:60], p["has_zotpress"], n_zp, p["char_count"]))

refs = R.extract_and_fetch_references(p["content"], p["links"], p["title"])
print("=== %d referencias (la numeracion que vera el modelo) ===" % len(refs))
for i, r in enumerate(refs, 1):
    ab = str(r.get("abstract") or "")
    print("  [%d] src=%s abstract=%d doi=%s pub=%r title=%r" % (
        i, r.get("source"), len(ab), r.get("doi"),
        str(r.get("publication"))[:34], str(r.get("title"))[:58]))

ok = R.process_single_post(0, 1, p)
final = cap.get("content", "")
pre = cap.get("pre", "")
print("\nprocess_single_post -> %s | modo=%s" % (ok, "SAVE" if SAVE else "DRY"))

# --- diagnostico de citas
print("citas en CRUDO:", R.CITE_RE.findall(pre))
print("citas tras saneado:", cap.get("cited"), "| n_refs:", cap.get("n_refs"))
print("corchetes sueltos del crudo:", re.findall(r"\[[^\]]{0,24}\]", pre)[:12])

# --- diagnostico de acordeon (medido, nunca por el summary)
print("acordeones (items por bloque):", R._accordion_groups(final) if final else "(sin contenido)")
for t, inner in R._accordion_item_spans(final):
    print("   - item %r -> %d pal" % (t, len(R._editorial_plain_text(inner).split())))
orig_words = len(R._editorial_plain_text(p["content"]).split())
print("problemas validador:", R._schematic_issues(final, orig_words) or "(ninguno)")
print("palabras visibles:", len(R._visible_plain_text(final).split()),
      "| plegadas:", len(R._folded_plain_text(final).split()))
print("resumen del modelo (NO FIARSE):", cap.get("summary", "")[:200])

try:
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "raw_%d.html" % PID), "w").write(pre)
    open(os.path.join(OUT, "final_%d.html" % PID), "w").write(final)
    print("volcados en %s/{raw,final}_%d.html" % (OUT, PID))
except OSError as exc:
    print("(sin /out montado: %s)" % exc)

# Si SAVE: verificar LEYENDO DE WORDPRESS (un save correcto no prueba el estado).
#   wp eval-file con: get_post_meta(PID,'_editorial_rewritten_content',true)
# Y comprobar que post_content publicado sigue intacto.
