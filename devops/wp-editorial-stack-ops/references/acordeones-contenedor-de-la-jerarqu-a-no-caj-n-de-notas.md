# Acordeones: contenedor de la JERARQUÍA, no cajón de notas

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


Error de diseño que denunció el usuario (2026-11-15): la regla decía «usa el
acordeón solo para aclaraciones secundarias», el few-shot se llamaba literalmente
*Más detalles*, y `_len_ok` contaba las palabras **dentro** del acordeón contra el
tope de 400. Resultado: acordeón = trastero de baladí y jerarquía real volcada en
línea. Medido en las 334 publicadas: 190 acordeones, **89 de un solo ítem**, 45
posts aplicados por el pipeline con ese patrón.

- Semántica buena = la del estilo de casa (ej. posts 1719 DSM-5, 949 EEG, 2588
  pares craneales): **un acordeón = una jerarquía, un ítem = una rama**, y el
  título es la etiqueta de la rama («GMFCS III», «Escalón 1», «Fase neonatal»).
- Markup válido = Otter: `wp:themeisle-blocks/accordion` con id
  `wp-block-themeisle-blocks-accordion-<8 hex>`, clase `... exclusive`, ítems
  `wp:themeisle-blocks/accordion-item` con `title` en el comentario de bloque y
  `<details class="...-item"><summary class="...-item__title"><div>Título</div>
  </summary><div class="...-item__content">`. Prohibido el bloque nativo
  `wp:details` / `<details class="wp-block-details">`.
- Prohibido también (y ahora lo rechaza el validador, no es una nota de estilo):
  título genérico («Más detalles», «Detalles técnicos», «+», «Ver más»),
  acordeón de 1 ítem, ítem con <12 palabras, acordeones anidados.
- El interior plegado **no computa** en el presupuesto visible: 400 palabras
  visibles y 900 totales (visible + plegado). Sin esto la regla es inaplicable,
  porque plegar no ahorraría nada y el modelo sigue volcando en línea.
- Helpers en `editorial_reviewer.py`, todos antes de `_schematic_issues`:
  `normalize_accordion_markup`, `_accordion_item_spans`, `_visible_plain_text`,
  `_folded_plain_text`, `_accordion_groups`, `_accordion_issues`,
  `_parallel_branches`, `_fold_requirement_issue`.
- **El prose del prompt no fuerza el markup en un modelo local.** Quitar el
  acordeón malo sin exigir nada = el modelo simplemente no pliega. Lo que
  funciona es devolverlo como issue para que entre por el retry:
  `_parallel_branches` cuenta ramas paralelas del ORIGINAL (≥3 del mismo tronco:
  GMFCS I–V, Escalón 1/2, o ≥3 viñetas `<strong>Etiqueta:</strong>` con prefijo
  común) y `_fold_requirement_issue` exige el plegado si la propuesta no tiene
  ningún ítem.
- Ese deseo es **blando** (`_assess` separa duros de plegado): si el reintento
  sigue sin plegar pero lo duro está limpio, la propuesta se acepta igual
  (`not hard_retry`). Perderla cuesta más que un acordeón que no salió.
  Verificado con el arnés: 7315 pasa de 0 ítems a 3 («Niveles I y II (Marcha)»,
  «Niveles III y IV (Silla de ruedas)», «Nivel V (Dependencia total)», 94 pal
  plegadas) y 8711 de 1 ítem roto a «GMFCS III/IV/V».
- **No fiarse del `changes_summary`**, ni de sus alegaciones sobre el original.
  Sobre el markup: decía «eliminado el acordeón» / «con acordeones por nivel»
  cuando el bloque medido era lo contrario. Sobre el contenido: llegó a afirmar
  que había eliminado «niveles 0-IV y criterios diagnósticos erróneos» de una
  entrada publicada que usa I–V y los tiene bien — **inventó el error para
  justificar la reescritura**. Antes de retransmitir al usuario «el modelo ha
  corregido un error clínico», imprime los pasajes del `post_content` publicado y
  compruébalos. Creer solo a lo medido: `_accordion_groups`,
  `_folded_plain_text`, `CITE_RE` y el texto original.
- Un `⛔ GATE figuras post NNNN: ... block:host-fabricado <url>` no prueba que la
  propuesta guardada lleve esa URL: el gate la expurga antes de escribir. Compara
  el número de coincidencias en ORIGINAL y en `_editorial_rewritten_content`
  antes de reportarlo como bug; lo habitual es que sea el modelo intentando
  placeholders (`via.placeholder.com/...`) y el gate funcionando.
- El prompt lleva además un ejemplo de acordeón de 2 ítems con títulos de rama
  (el few-shot manda sobre la regla abstracta: mientras el ejemplo se llamara
  «Más detalles», todas las propuestas salían con «Más detalles»).
  pide wp:details, TODAS las propuestas saldrán así. Regla + ejemplo de
  markup + validación en `_schematic_issues` que rechaza wp:details.
- Conversión masiva: regex sobre los bloques, `to_blocks()` para envolver
  ul/p → wp:list/wp:paragraph dentro del item, plan JSON con
  `md5 + content_b64` y applier PHP con guarda de md5 y backup en meta.
- Convertir también `_editorial_rewritten_content` (las propuestas
  pendientes): si no, al aplicarlas vuelve el bloque prohibido.

