---
name: zotero-inline-citations
description: "Citar cada afirmación con subíndice [n] buscado en Zotero."
version: 1.0.0
author: arkantu, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [zotero, citas, citaciones, vancouver, subindices, bibliografia, semantic-search]
    related_skills: [zotero-mcp-index-ops, zotero-graph-skill]
---

# zotero-inline-citations — Subíndices Vancouver desde Zotero

Dado un texto con afirmaciones clínicas/científicas, detecta cada dato
referenciable, busca la ÚNICA fuente que lo sustenta en la biblioteca Zotero
(por búsqueda semántica), y coloca el subíndice `[n]` justo tras la afirmación.
Cierra con la lista bibliográfica numerada en estilo Vancouver. Numeración
dinámica: **primera aparición por orden de cita**.

Puede devolver el texto citado y la lista de referencias por separado (para
pegarlo en el editor que uses), o insertarlo directamente si el documento es
editable por el agente.

## When to Use

- El usuario tiene un texto (revisión, introducción, resumen, informe) y quiere
  referenciar cada afirmación con su fuente bibliográfica real de Zotero.
- Quiere numeración automática Vancouver `[1],[2,3]` y su bibliografía final.
- NO: comprobar/operar el índice (skill zotero-mcp-index-ops), ni metaanálisis
  (zotero-graph-skill), ni inventar datos clínicos.

## Reglas de numeración Vancouver (obligatorias)

1. **Primera aparición**: la primera vez que una fuente se cita, recibe el
   siguiente número libre. Si la misma fuente se repite después, se REUTILIZA su
   número (no se renumera).
2. **Varias fuentes juntas**: misma afirmación sostenida por 2+ fuentes →
   consolidar en un solo subíndice `[1,3,4]`, números ascendentes, sin "." ni
   espacios entre ellos (`[1-3]` solo si son 3+ consecutivos).
3. **Subíndice tras el dato**: el marcador va INMEDIATAMENTE después de la
   afirmación/número, ANTES de la puntuación (coma, punto): `...el 84.9%[1] de
   los pacientes...`. Nunca a mitad de sintaxis donde rompa la lectura; si la
   afirmación lleva punto, el marcador va antes del punto.
4. **Lista final**: numerada en el orden de primera aparición que aparece en
   el texto; cada entrada es la cita formateada Vancouver de la fuente.
5. **Una afirmación → 1-2 fuentes idealmente**; 3+ solo si el dato es
   consensuado y es legítimo acumular. Nunca citar fuentes que no sostengan el
   dato exacto.

## Flujo

1. **Leer el texto y segmentar**: identifica cada afirmación que contenga un dato
   referenciable (cifra, porcentaje, dosis, hallazgo, clasificación, resultado
   clínico, recomendación). Una afirmación = una unidad de cita.
2. **Buscar la fuente** por afirmación con `zotero_semantic_search(query=<la
   afirmación clínicamente formulada>, limit=3)`. Preferir el `matched_passage`
   (ventana citable del PDF que solapa la query) para confirmar que la fuente
   realmente sostiene el dato, NO solo el abstract a ciegas.
3. **Confirmar la verosimilitud**: el resultado debe apoyar explícitamente el
   número/afirmación. Si la búsqueda devuelve algo tangencial o con baja
   Relevance (<0.5), descartarlo y reformular la query una vez. Si aun así no
   hay fuente fiable, DEJAR la afirmación sin subíndice y anotarlo en un bloque
   `[PENDIENTE REF]` — nunca inventar la referencia.
4. **Resolver Item Key → cita**: `zotero_semantic_search` devuelve el **Item
   Key** (`R8TXK9PL`), no la citation key de BetterBibTeX. Para la entrada de
   la lista: `zotero_export_bibliography` (estilo CSL/Vancouver) pasando el Item
   Key. NUNCA inventar `autorAño` a partir del Item Key.
5. **Asignar números** siguiendo las reglas Vancouver (mapa fuente→número en
   orden de primera aparición).
6. **Emitir**: texto con los subíndices `[n]` insertados + bloque final de
   referencias numeradas. Si el documento lo abre el agente (markdown, docx),
   escribirlo en archivo; si es para pegar, entregarlo en el chat.

## Pitfalls

- **No inventar referencias ni keys** (`ABC12345`, `autorAño` fabricado). Si
  `zotero_semantic_search` no da fuente fiable con Relevance>=0.5, la afirmación
  queda SIN marcar y se reporta `[PENDIENTE REF]`; es un fallo legítimo y
  visible, mejor que una cita falsa.
- **Una misma fuente reutiliza su número** — es el error más común: no repetir
  `[1]...[2]...[3]...` para la misma referencia como si fueran nuevas.
- **Relevance <0.5 o matched_passage vacío** = la fuente no sostiene el dato;
  no forzar la cita por tener algo que citar.
- La búsqueda semántica necesita el índice construido: si
  `zotero_get_search_database_status` no está listo, `zotero_update_search_database`
  (incremental, barato). Ver skill zotero-mcp-index-ops para el estado del índice
  y el debug.
- El marcador va antes de la puntuación y tras el dato exacto, no en cualquier
  sitio de la frase.
- Si el texto entrega un dato que la fuente NO contiene aunque el tema encaje,
  descartar: la cita debe sostener el dato, no solo el tema.

## Verificación

Tras cualquier pasada, comprobar:
- Cada `[n]` en el texto tiene entrada en la lista final y viceversa (biyección).
- Los números de la lista están en orden de primera aparición.
- Ningún marcador quedó aislado tras puntuación incorrecta (debe ir antes del
  punto/coma).
- No hay citas inventadas: toda fuente salió de la búsqueda semántica o de un
  Item Key real.
