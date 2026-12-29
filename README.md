# hermes-skills

Biblioteca de skills de [Hermes Agent](https://hermes-agent.nousresearch.com) de arkantu, organizada por dominio con gateways.

## Estructura

Cada categoría es un directorio; los grupos de ≥3 skills de la misma familia viven en una subcategoría indexada por un **gateway** (`<grupo>-lab`). El índice activo solo muestra gateways + skills de uso frecuente; el resto se carga bajo demanda con `skill_view(name)`.

| Categoría | Gateways | Contenido |
|---|---|---|
| `devops/` | `security-lab`, `stacks-lab`, `hardware-lab`, `homelab-lab` | homelab, swarm, storage, hardware, ciberseguridad |
| `mlops/` | `inference-lab` | V100, RX480, NPU, serving (ninfer, vllm, llama.cpp, openvino) |
| `research/` | `research-lab`, `zotero-lab` | bioinformática, Zotero, OPE, genómica |
| `productivity/` | `office-lab`, `writing-lab` | Office, OCR, facturación, escritura anti-AI-isms |
| `software-development/` | `superpowers-lab` | metodología dev, code review, worktrees |
| `creative/` | `creative-lab` | drawio, sketch, figura científica, patentes |
| `autonomous-ai-agents/` | `agents-lab` | tooling de agentes Hermes |
| `3d-printing/`, `web/` | — | sculta, blocked-page-recovery |

## Política

`productivity/skill-librarian` define la convención: nombres en minúsculas-con-guion, gateways `<grupo>-lab`, duplicadas archivadas en `.archive/` (no versionadas). Un cron semanal (`skill-audit`) mide uso de 30 días y consolida las skills muertas en su gateway.

## Instalar

```bash
git clone https://github.com/xukrutdonut/hermes-skills.git ~/.hermes/skills.new
# fusiona o enlaza lo que quieras en ~/.hermes/skills
```