---
name: superpowers-lab
description: Gateway del residual de obra/superpowers (code review, worktrees, integración de rama, dispatch paralelo). El workflow de código lo manda disciplined-vibe-coding.
---

# Superpowers Lab — gateway

Residual de `software-development/superpowers/` tras retirar las 4 duplicadas de disciplined-vibe-coding (brainstorming, writing-plans, executing-plans, verification-before-completion → archivadas en `.archive/superpowers-dup/`). Carga con `skill_view(name)` solo la que corresponda.

| Skill | Cuándo |
|---|---|
| requesting-code-review | al completar tareas o features grandes, antes de merge, para verificar que cumple requirements |
| receiving-code-review | al recibir feedback de review: rigor técnico y verificación, no acuerdo performático |
| using-git-worktrees | trabajo de feature aislado del workspace actual |
| finishing-a-development-branch | implementación completa y tests en verde: decidir cómo integrar el trabajo |
| dispatching-parallel-agents | 2+ tareas independientes sin estado compartido ni dependencias secuenciales |

Workflow de código por defecto: plugin `disciplined-vibe-coding` (intake → plan → execute → verify). Complementarias sueltas: `test-driven-development`, `systematic-debugging`, `github`, `hermes-agent-skill-authoring`.