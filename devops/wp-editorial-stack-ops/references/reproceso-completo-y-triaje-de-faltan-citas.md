# Reproceso completo y triaje de «faltan citas»

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.

- Reencolar TODO = poner `_editorial_review_status='pending'` en las publicadas; la
  cola es `NOT EXISTS OR ='pending'`, y `review_status='reviewed'`/`retry_count` **solo
  se escriben al guardar**, así que una propuesta omitida no suma intentos y vuelve a
  intentarse cada ciclo indefinidamente. Para cortocircuitarlo existe
  `_editorial_fail_count` (+1 al omitir, 0 al guardar, filtrado por RETRY_MAX).
- Antes de reprocesar, **respaldar las propuestas**: se pisán. Ojo: `WP_CONTENT_DIR.
  '/../backups_editorial'` cae dentro de `public_html` en Hostinger (descargable por
  URL). Sacar a `~/backups_editorial` y verificar con `curl -sI` que da 404.
- «≥2 fuentes con contenido» **no** significa «≥2 fuentes relevantes». El buscador
  semántico devuelve papers con abstract largo pero de otro tema (en un post de
  nirsevimab trajo crisis neonatal y TMS; en uno de remisiones administrativas a
  SIFCO, isquemia medular). Ahí citar sería **fabricar pertinencia**: no citar es
  correcto. Decisión por entrada: imprimir los TÍTULOS de las fuentes junto al título
  del post y juzgar a ojo; solo entonces reencolar.
- Para forzar citas en una entrada concreta, NO hay que tocar el prompt: el pipeline
  lee `_editorial_feedback` (array con date/reason_key/reason/comment) vía
  `fetch_feedback_context()` y lo inyecta como instrucciones. Añadir una entrada
  marcada como automática («(control de calidad automático, no un rechazo del
  editor)») es el camino previsto. Efecto medido: 0→8 citas (334), 0→4/4 (7981),
  0→3/7 (7276).
- Regla de forma británica que se comía propuestas: párrafo de 46 palabras con máximo
  45. En `acc-6`, tras agotar el retry solo queda **forma** (párrafo ≤55, falta lista o
  encabezado) => se guarda la mejor versión y se anota `· ⚠️ Aceptada con avisos de
  forma: …` en el resumen; las duras de verdad (`wp:details`, acordeón de 1 ítem,
  títulos genéricos, figura sin pie, longitud fuera de rango) siguen tirando.

