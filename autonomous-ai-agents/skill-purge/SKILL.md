---
name: skill-purge
version: 1.0.0
author: Hermes Agent
license: MIT
description: Audit, merge, trim and adopt Hermes skills.
metadata:
  hermes:
    tags: [skills, purge, merge, curation, cleanup]
    related_skills: [hermes-agent, hermes-agent-skill-authoring, session-librarian]
---

# Purga y fusión de skills de Hermes

Procedimiento probado para reducir y ordenar el catálogo de skills sin perder contenido ni romper referencias. Usar cuando el usuario pide «purga las skills», «fusiona las que se puedan», «elimina las obsoletas».

## When to Use
- El usuario pide limpiar/agrupar/eliminar skills.
- El usuario pasa una lista de skills populares (top-skills, registries) y pide instalar las que complementen, o comparar un repo externo contra lo ya instalado y fusionar.
- Hay skills duplicadas o que apuntan a servicios que ya no existen.
- Se quiere verificar que una skill no deja referencias colgantes tras eliminarla.

## Fase 1 — Auditoría (evidencia antes de tocar nada)
1. **Uso real**: leer `~/.hermes/skills/.usage.json` (y `skills_list`) para sacar usos por skill y antigüedad. Más usadas = proteger; 0 usos + >90 días = candidatas a eliminar.
2. **Infraestructura viva**: sondear qué servicios corren de verdad en este host (puertos, procesos, binarios) antes de declarar una skill «obsoleta». Una skill puede estar inactiva pero su servicio seguir instalado (p. ej. LM Studio flatpak presente aunque idle → NO eliminar, fusionar).
3. **Estado del curador**: `.curator_state` marca `stale` = falta de uso reciente, no igual a servicio inexistente. No mezclar ambos criterios.
4. **Archivadas**: las skills en `.archive/` ya no cuentan; no volver a analizarlas como vivas.

## Fase 2 — Decidir (KEEP / MERGE / DELETE / IMPROVE por skill)
- **DELETE** (con confirmación del usuario, es destructivo): servicios muertos (verificado en vivo), toolkits 0 usos/90+ días. Ojo: las skills del catálogo integrado se pueden reinstalar; las propias del usuario no.
- **MERGE**: skills del mismo servicio/asunto. Criterio: absorber en la más grande/usada, llevando el contenido ÚNICO de la absorbida (no el duplicado).
- **IMPROVE**: descripciones desactualizadas (≤60 caracteres, «Use when …», sin repetir categoría), enlaces colgantes, comentarios obsoletos.
- Lean el contenido real (skill_view) antes de fusionar/eliminar; no decidir solo por el nombre.

## Fase 3 — Fusionar conservando TODO el contenido
1. Leer la **absorbida completa** con `skill_view` (incluye sus archivos vinculados: `scripts/`, `references/`).
2. Ver qué aporta de ÚNICO frente a la absorbedora (suele cubrir ya parte).
3. **Portar el contenido único** a la absorbedora como sección nueva o, si la absorbedora ya es grande (>40 KB lo avisa el linter), como archivo de referencia del tema + una sección-puntero corta en el cuerpo.
4. **Mover los archivos vinculados** de la absorbida a la absorbedora (ej. `scripts/<nombre>.sh`) con `skill_manage write_file`, y ajustar las rutas que apunten a ellos.
5. **Actualizar la descripción** de la absorbedora si el alcance cambia (mantener ≤60 caracteres: `skill_manage patch` rechaza más, con «aborted batch» si va en un lote con otros ops).
6. **Eliminar la absorbida** (`skill_manage delete` — DEBE ser la única op de su llamada; no compone con patch/write_file).

## Fase 4 — Verificar (sin referencias colgantes)
```bash
find ~/.hermes/skills -name SKILL.md -not -path '*/.*/*' | wc -l   # conteo final
skills_list                                                    # lista autoritativa
# referencias colgantes a skills eliminadas/fusionadas:
grep -rn <skill1> <skill2> ... --include=*.md ~/.hermes/skills | grep -v '^.*\.archive/'
```
Cada hit: decidir si es enlace real (related_skills / ruta) → corregir, o solo prosa/binario (p. ej. `bin/scienceclaw-investigate` es el binario del CLI, no una skill) → ignorar.

## Adoptar skills externas (de listas top-skills o repos GitHub)
Procedimiento cuando el usuario pasa una lista/classification de skills populares y pide «instala las que me complementen» o «revisa si tienen más que lo que tengo y fusionamos»:
1. **Clonar con `--depth 1` en /tmp** y listar `skills/*/SKILL.md` (o el directorio de skills del repo) antes de decidir nada. Un repo puede traer 15 o 818 skills.
2. **Comparar contra el índice actual** (`skills_list`): descartar las que ya cubre algo propio (p. ej. TDD/debugging ya existen; un meta-skill de observación de sesiones es redundante con `skill_manage`+`skill-purge`).
3. **Instalar subconjunto curado, nunca el repo entero**: las 818 skills de ciberseguridad se reducen a ~20 relevantes al homelab (linux/auditd, red, contenedores, TLS, IR, GitHub Actions). Inflar el índice con skills que nunca se activan cuesta contexto en cada sesión.
4. **Copiar el directorio completo de la skill** (`cp -r repo/skills/<nombre> ~/.hermes/skills/`), no solo el SKILL.md: muchas llevan `scripts/` y assets que el cuerpo referencia.
5. **Verificar con `skills_list`** tras copiar: debe aparecer el nombre exacto; si no, el frontmatter está roto (YAML con dos puntos sin comillas es la causa típica).
6. **No instalar skills meta del propio framework** (`using-X`, `diagnosing-X`): solo funcionan dentro de su harness y duplican lo que ya haces a demanda.

## Fase 5 — Agrupar con gateway (evitar crecimiento del índice)
Cada skill instalada suma una línea al índice que se carga en toda sesión. Cuando el subconjunto curado pasa de ~3 skills del mismo dominio, agrúpalas en vez de dejarlas sueltas en la raíz:
1. **Mover** los directorios de skill a una subcategoría: `mkdir -p ~/.hermes/skills/<categoria>/<grupo> && mv <skill> .../<grupo>/` (ej. `devops/security/`, `mlops/inference/`, `software-development/superpowers/`).
2. **Escribir UN gateway** `<categoria>/<grupo>/<grupo>-lab/SKILL.md`: descripción ≤60 chars con «Gateway de las N skills de <dominio>. Usa cuando …no encaje en <skill existente>», y una tabla `| skill | cuándo |` con el disparador de cada una. El gateway es lo único que se carga; las N skills se leen con `skill_view(name)` solo cuando la tabla las pide.
3. **Dejar las sueltas individuales** solo si son de dominio único (1-2 skills sin grupo claro): moverlas a su categoría existente sin gateway.
4. **Verificar** con `skill_view(<gateway>)`: debe devolver la tabla completa y `readiness_status: available`.
Un gateway por grupo, nunca uno por skill. Si el grupo crece, se añade una fila a la tabla del gateway existente, no un gateway nuevo.

## Trampas
- **Cancelar una instalación a medias deja restos repartidos**: al abortar un `setup.sh` de plugin hay que revisar y limpiar cada artefacto que el script pudo crear — runtime instalado (bun/node), dir de datos (`~/brain`, `~/.gbrain`), rol/BD de Postgres, crons creados, entrada MCP (`hermes mcp list`), wrapper en `~/.local/bin` y `~/.hermes/scripts`, y el plugin en `~/.hermes/plugins`. Comprobar cada uno por separado antes de dar la cancelación por hecha.
- `skill_manage delete` es BORRADO DURO: no mueve a `.archive/` ni borra la clave de `.usage.json` de forma predecible. La única recuperación es el snapshot del curador `~/.hermes/skills/.curator_backups/<ts>/skills.tar.gz` (se crea a diario; verificar ANTES de borrar que la skill está en el tarball más cercano: `tarfile.getnames()`). Si no está, el contenido se pierde.
- Para aligerar skills >40 KB en masa, usar un script Python determinista (extraer secciones `##` a `references/<slug>.md`, dejar stub con puntero+teaser) en vez de patches uno a uno. Verificar después contra el tarball del curador: cada sección movida debe estar íntegra en su reference Y tener stub con puntero en el cuerpo.
- El matching por prefijo de título falla con títulos que empiezan por comillas (`"apt-fast error"...`); usar startswith sin comillas o buscar por substring.
- Al patchear el frontmatter, una `description:` con dos puntos sin comillas rompe el YAML y el lote se aborta con rollback (`mapping values are not allowed here`); entrecomillar siempre.
- Al mover secciones a references, los títulos con acentos/eñes generan slugs con caracteres raros (`p-blico`); acceptable pero mejor transliterar.
- `skill_manage patch` con descripción >60 caracteres **aborta todo el lote** (rollback). Corregir la descripción (≤60) y reintentar.
- `delete` no compone con otros ops: una llamada por skill.
- Al fusionar por `patch` anclado al final del archivo, el `old_string` multilínea debe coincidir EXACTO con el salto de línea real (el archivo envuelve distinto que tu string): usar un ancla de una sola línea para evitar «Could not find a match».
- El linter avisa de oversized-body (>40 KB): no meter un cuerpo gigante en la absorbedora; usar referencias.
- Las rutas de los archivos vinculados quedan apuntando a la skill borrada si no las reescribes (p. ej. una referencia de censo que se movió a la absorbedora).
- **Puerta de necesidad antes de instalar**: antes de instalar un plugin/skill nuevo, comparar contra lo ya instalado y decir si es redundante (ej. gbrain keyless solo añade FTS keyword que `fact_store` ya cubre). El usuario pregunta «realmente lo necesito?» — responder con la comparación, no con la lista de features.
- **Fila del catálogo en `not_connected` tras `manage_catalog install` = NO instalada**: la fila puede asentarse como «installed» pero el estado real ser `not_connected` (skill nunca copiada). Verificar con `skills_list`/`find ~/.hermes/skills` antes de darla por hecha; si no está, no hay nada que desinstalar.
- **`hermes skills uninstall <id>` pide confirmación** y sin stdin la cancela: pasar `yes | hermes skills uninstall <id>`. El uninstall de plugin (`hermes plugins uninstall`) no pregunta pero solo borra `~/.hermes/plugins/<name>`; los restos del setup van por la trampas de arriba.

## Mejoras posteriores
- Mover profundidad de skills >40-50 KB a `references/` (el linter lo pide) — el cuerpo queda con las reglas siempre activas (~200 líneas) y el detalle en la referencia.

## Lección de delegación (contexto)
Cuando `delegation.model` está vacío en `config.yaml`, el subagente **hereda el modelo del padre** pero con el `delegation.provider` configurado: si el backend local no sirve ese modelo, el hijo muere con `HTTP 404: model … not found` (pasa con el proveedor `custom` apuntando a ninfer/OVMS). Fijar siempre `delegation.model` al id exacto que sirve el backend (`hermes config set delegation.model <id>`) y probar con un subagente trivial.
