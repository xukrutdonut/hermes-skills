---
name: skill-librarian
description: "Política de la biblioteca de skills: gateway por grupo, auditoría de uso y consolidación automática. Usa cuando haya que podar, fusionar o reorganizar skills, o al revisar el informe de la auditoría semanal."
---

# Skill Librarian — política de la biblioteca

Objetivo: la biblioteca crece por instalación, pero el **índice activo** (lo que se inyecta en contexto) solo muestra gateways + skills de uso frecuente. El resto vive en subcategorías indexadas por su gateway.

## Estructura y nombres
- Convención de nombres: skills en minúsculas-con-guion, verbo-sustantivo (`operar-X`, `analizar-Y` donde aplique); gateways siempre `<grupo>-lab`.
- Skills de uso frecuente o crítico: en la raíz de su categoría (`devops/`, `mlops/`, `research/`, `productivity/`, `software-development/`, `creative/`, `autonomous-ai-agents/`, `3d-printing/`, `web/`).
- Grupos ≥3 de la misma familia: subcategoría con un **gateway** (`<grupo>-lab/SKILL.md`) que los indexa. El gateway se carga; las skills del grupo solo con `skill_view(name)`.
- Gateways actuales: `security-lab`, `superpowers-lab`, `writing-lab`, `inference-lab`, `creative-lab`, `stacks-lab`, `hardware-lab`, `research-lab`, `office-lab`, `agents-lab`, `homelab-lab`, `zotero-lab`.
- Duplicadas retiradas se archivan en `.archive/<grupo>-dup/`, nunca se borran.

## Auditoría semanal (cron `skill-audit`)
1. Listar la biblioteca (`skills_list` + `find ~/.hermes/skills -name SKILL.md -not -path '*/.archive/*'`).
2. Medir uso de los últimos 30 días con datos, no con memoria: en `~/.hermes/state.db` tabla `messages`, regex `skill_view.{0,80}?name["':= ]+([a-z0-9_-]+)` sobre `content` de los mensajes de los últimos 30 días; contar por nombre. Complemento: `~/.hermes/hermes_otel_local.db` tabla `events` (spans) para lifecycle de skills. `session_search` solo da usos explícitos y subregistra — usar como confirmación, no como fuente principal.
3. Clasificar: **activa** (usada ≥1 vez), **fría** (0 usos pero crítica para un dominio activo), **muerta** (0 usos y dominio inactivo).
4. Mover las muertas a la subcategoría de su gateway; si el grupo no tiene gateway, crearlo.
5. Ninguna skill se borra sin confirmación: se mueve, nunca se pierde.
6. Informar: movidas, frías mantenidas, candidatos a borrado.

## Fusionar y resumir
- Duplicadas: conservar la más rica (más references/scripts/templates) como canónica; la otra a `.archive/<grupo>-dup/`. No borrar.
- Skills infladas (>400 líneas de prosa): compactar delegando a un subagente que lea el SKILL.md + referencias y devuelva la versión apretada conservando TODOS los comandos, rutas, valores y trampas; cortar solo prosa y repeticiones. Frontmatter intacto. Presupuesto ~300-350 líneas. Verificar con `wc -l` y `read_file` que el frontmatter sobrevive.
- Renombrar al aplicar la convención de nombres; actualizar la tabla del gateway en la misma pasada.

## Repositorio GitHub
- Repo: `xukrutdonut/hermes-skills` (privado). `git init` en `~/.hermes/skills`, remote origin, `.gitignore` con `.archive/`, `.locks/`, `__pycache__/`.
- Commitear la estructura y, al terminar el trabajo de consolidación, `git push`. Subir cuando el trabajo esté terminado, no a mitad.

## Reglas
- Un gateway por familia, nunca anidar gateways.
- El description del gateway empieza por "Gateway de …" y enumera cuándo cargar cada skill.
- Al instalar una skill nueva: colocarla en su categoría y, si el grupo ya tiene gateway, añadirla a la tabla del gateway en vez de dejarla suelta.