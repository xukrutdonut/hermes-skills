# Referencias: por qué una entrada sale con 0 citas

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Caso real (7315 «GMFCS E&R», 2026-11-15): propuesta con **0 citas de 5 fuentes**.
No era `sanitize_citations` (el crudo del modelo ya no tenía ni un corchete), era
la lista de fuentes: las 5 eran **marcadores web** de Zotero (`ESHG Courses`,
`HGMD home page`) con `abstractNote` vacío, sin DOI ni revista. Ante fuentes sin
contenido, el modelo hace lo correcto: **no cita nada**. El bug era del pipeline
de referencias, no del modelo.

- Causa primera: `extract_and_fetch_references` solo parsea `[zotpress ... items=`
  (línea del regex `items=["']?\{?(?:[0-9]+:)?([A-Za-z0-9]+)`). Los shortcodes por
  **colección** (`[zotpress library="1" collection="GMFCS_E&R"]`) no dan ninguna
  clave → cae al buscador semántico. Y la colección puede ni existir: en la
  biblioteca personal (1325 colecciones) no hay ninguna con «gmfcs».
- La API de Zotero **pagina a 100** por defecto: sin bucle `start/limit` se
  ven 100 colecciones y se concluye «no existe» con razón equivocada. Recorrer
  hasta `len(page) < 100`.
- `zotero_get_item_metadata` del MCP no trae abstract ni DOI; quien los trae es
  la API directa (`fetch_zotero_item`). Y para un ítipo `webpage` están vacíos
  de verdad, no es un fallo de parseo.
- Arreglo aplicado en `fetch_zotero_mcp_references`:
  1. enriquecer por DOI **también** en la rama MCP (antes solo se hacía en la de
     `items=`, bug de paridad);
  2. si sigue vacío, sacar texto del PDF adjunto con `_pdf_snippet` →
     `zotero_read_pdf_pages {item_key, start_page:1, end_page:2, format:"text"}`
     (el cliente solo envuelve 3 tools, pero `call_tool` acepta cualquier nombre;
     hay que hacer `tools/list` con `c._post` dentro de `c._lock` para descubrirlas);
  3. **descartar** la ref si el abstract no llega a 200 caracteres, en vez de
     admitirla solo por tener título (el filtro viejo era `title or abstract`);
  4. pedir `limit*3` candidatos y quedarse con `limit` usables, avisando cuántas
     se tiraron.
- Con ≥2 fuentes reales y ninguna `[n]` en el texto, se emite un **deseo blando**
   (`FALTA CITAS`) que entra por el retry — mismo truco que con el acordeón: el
   prose del prompt no basta, lo que fuerza es devolverlo como issue.
- **Ese aviso tiene que seguir siendo blando.** Filtrar el contenido vacío deja
  fuentes *rellenas de abstract* pero **topicamente ajenas** al post: en entradas
  de gestión sanitaria local (p. ej. «remisiones a SIFCO en la CV») el modelo ve 5
  fuentes con abstract y no cita ninguna, y **acierta** — citarlas sería inventar
  respaldo. Endurecer el aviso a regla dura tiraría propuestas legítimas o
  empujar al modelo a poner corchetes de adorno. Ante «0 de N», juzga primero la
  **relevancia** de las N, no la cantidad: la regla buena es «¿estas fuentes
  sostienen alguna afirmación de este texto?».
- Resultado en 7315: de 5 fuentes basura a 2 reales (abstracts de 2287 y 1663
  chars con DOI), 13 descartadas, **4 citas**, acordeón de 2 ítems con títulos de
  rama, `wp:details` = 0, y `post_content` intacto.
- Regla de oro al diagnosticar «0 citas»: mirar el **crudo antes de**
  `sanitize_citations` (envolver la función con un spy en un arnés) y los
  `abstract_len` de las refs. Si el crudo no tiene corchetes, el problema es de
  material de partida, no del saneado.

