# OCR de figuras, bibliografía y citas in-text (mesh + zotero-mcp)

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


- Todo el LLM (reescritura, OCR, visión) apunta al **mismo endpoint directo**
  `http://192.168.0.100:8090/v1` con modelo `qwen3.8-35b-a3b` (ninfer,
  multimodal): `LLM_API_URL`, `OCR_API_URL` y `VISION_MODEL` llevan el mismo
  url/model. ninfer no exige `Bearer`, pero `LLM_API_KEY` se conserva igual.
  Antes (estado 2026-11) cada pasada iba por LiteLLM `.100:4000` con alias
  `chat`/`ocr`/`vision`; ya no. No apuntar el reviewer al Hailo
  (`192.168.0.80:8089`).
- El pase de medios corre DENTRO del proceso del reviewer
  (`run_media_cycle()` al cierre de cada ciclo): las variables `OCR_*`
  (`OCR_ENABLED`, `OCR_API_URL`, `OCR_MODEL=ocr`, `OCR_MAX_FIGURES=8`,
  `OCR_MAX_CHARS=900`, `OCR_MAX_BYTES`, `OCR_TIMEOUT`) van en el servicio
  `wp-editorial_reviewer`, no en un servicio nuevo.
- El OCR se pide por URL pública de la imagen (`_abs_url` + `_img_bytes`,
  User-Agent propio, `Accept` de imágenes, tope 7 MiB) y se cachea en
  memoria por URL. Coste medido 0,6-1,8 s por figura; un 404 se registra y
  no rompe el ciclo.
- **TRAMPA CRÍTICA: no anuncies `image/webp` ni `image/avif` en el `Accept`.**
  WordPress hace conversión al vuelo y devuelve WebP aunque la URL acabe en
  `.png`; ni el servidor OCR del Hailo ni Qwen3-VL aceptan WebP en un data URI
  y devuelven **400 Bad Request** (0,4-0,5 s, sin más pista que el código).
  `Accept: image/png,image/jpeg` devuelve el original. Aun así hay figuras
  cuyo fichero de origen **ya es `.webp`** en el sitio (p. ej.
  `586_2023_7868_Fig2_HTML.webp`): pedir png/jpeg no las salva. `_to_png()`
  (Pillow, `pillow>=10.0` en `requirements.txt`) reencodea cualquier formato
  a PNG antes de enviarlo; medido 1,0 s de descarga+conversión y luego
  2,4 s de descripción. Si falta Pillow el error debe seguir siendo legible
  (`formato no soportado: image/webp (falta Pillow)`), nunca un 400 mudo. Síntoma en producción: figuras que se quedan sin OCR una y otra
  vez, y `describe_figure` con `HTTPError HTTP Error 400: Bad Request`.
- **Auth al pasar por LiteLLM**: `_llm_json` y todo cliente del reviewer deben
  enviar `Authorization: Bearer <LLM_API_KEY>` cuando el endpoint es `:4000`
  (LM Studio directo lo ignora). Leer la clave con
  `os.environ.get("LLM_API_KEY", "")`, NO con `getattr(R, ...)` (el módulo no
  la define y devuelve vacío en silencio → `HTTP Error 401`).
- **Pies que son shortcodes**: si el `figcaption` es `[zotpress ...]` o
  `[embed]`, sáltalo en `_collect_targets`; sustituirlo borra la cita Zotero
  que ancla la figura.
- **Visión para figuras sin texto**: alias `vision` de LiteLLM →
  `qwen/qwen3-vl-4b` en LM Studio (:1234) junto al 35B. **Config estable obligatoria: 35B `-c 32768 --parallel 2` y VLM
  `-c 16384`, ambos `--ttl 86400`** → 30,3 GB usados, ~2,1 GB libres. Con
  `-c 65536 --parallel 4` solo quedaban 705 MiB y el conjunto es inestable:
  el 35B pide 21.269 MiB contiguos y con el 4B dentro falla con
  `cudaMalloc failed: out of memory`; al expirar el TTL del VLM (1 h) LM Studio
  descargó **también** el 35B y dejó la GPU a 0 MiB, con el reviewer en bucle
  de `No models loaded` y el ciclo parado sin error visible en sus logs. El
  contexto por petición sigue siendo 16k (32k/2), así que no se pierde nada.
  Diagnóstico rápido: `lms ps` (¿lista los dos?) y `nvidia-smi
  --query-gpu=memory.used` (¿0 MiB?); la causa fina está en
  `~/.lmstudio/server-logs/<mes>/<día>.log` (`cudaMalloc failed`, `Unloading
  model ... by user or API request`). Recargar en ese orden: primero 35B,
  luego VLM; el script de autostart `~/.local/bin/mesh-load-35b.sh` ya lo hace.
  **Verifica los números, no el estado `loaded`:** tras cualquier reconfiguración `lms ps`
  debe mostrar CONTEXT 32768 en el 35B y 16384 en el VLM. Un VLM recargado a 8k pasa
  inadvertido (sigue listado y responde) y solo se nota cuando una figura o tabla grande
  se describe mal.
  **MTP/speculative draft depende del número de slots:** gana con 1 stream (~1,3-1,5x) y
  puede perder con 2 (0,82x) o 4 (0,75x). El reviewer corre `NUM_WORKERS=2`, así que no
  cambies el draft `n_max` sin comparar tok/s con esos dos workers reales; la palanca
  barata de VRAM en esta tarjeta es `--parallel 2 -> 1` (~2,4 GB), no tocar el KV. `describe_figure(src)`
  traduce la imagen a un pie en español sin inventar hallazgos y **solo se
  llama cuando el OCR vuelve vacío** (fotos clínicas, RM, esquemas); con texto
  leído el 35B redacta mejor y más rápido. Medido: 3,4 s una figura normal,
  11 s una tabla densa de 1024 px; transcripción literal superior al Hailo
  (que confunde `l/I` en tablas). El 4B se descarga solo con `--ttl 3600`.
- El texto OCR entra en dos sitios: `extract_media_context` (contexto de la
  reescritura) y el prompt de `generate_captions`, como línea
  `TEXTO LEÍDO EN LA IMAGEN (OCR literal)`. En escalas, algoritmos y
  gráficos es la única fuente fiable de categorías, ejes y cifras: el
  prompt lo declara fuente principal y prohíbe inventar lo que no aparezca.
- Zotero MCP: `http://192.168.0.100:8766/sse` (SSE, 200 OK). El 8767 es otra
  instancia en `streamable-http` y devuelve 404 en `/sse`; no lo apuntes con
  un cliente SSE. `fetch_zotero_mcp_references` tarda 4-5,5 s y devuelve
  `key`, `title`, `authors`: suficiente para deduplicar.
- La búsqueda semántica se consulta SIEMPRE (no solo cuando faltan citas) y
  dedupe por `key` y por título normalizado; tope `ZOTERO_REF_MAX=8`. Quién
  cita y dónde lo decide el modelo, no el código.
- Citas: las fuentes se numeran `[1]..[N]` en el prompt y el modelo cierra
  con `[n]` la frase que sostienen. Post-proceso obligatorio:
  `sanitize_citations` borra números fuera de rango (el modelo inventa `[7]`
  con 3 fuentes) y `ensure_bibliography` añade la sección final en Vancouver
  con `<li value="n">` — `value` es imprescindible porque las citas usadas
  no son contiguas y un `<ol>` normal renumeraría.
- No añadas bibliografía si el artículo ya trae `[zotpress ...]` o un
  encabezado Bibliografía/Referencias: el tema la pinta y se duplicaría.

