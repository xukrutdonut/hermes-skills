---
name: homelab-lab
description: Gateway de las skills de operación del homelab (check-all, LAN/reachability, reverse proxy DNS). Usa cuando una tarea de homelab no encaje en homelab-security-hardening o homelab-system-troubleshooting.
---

# Homelab Lab — gateway

Índice en `devops/homelab/`. Carga con `skill_view(name)` solo la que corresponda.

| Skill | Cuándo |
|---|---|
| homelab-checkall-script-ops | editar o ampliar el script check-all.sh |
| homelab-lan-reachability | LAN no alcanza un servicio del homelab: puerto, UFW, Swarm |
| homelab-reverse-proxy-dns | arreglar DNS del homelab (AdGuard), hosts NPM y bucles Authelia |

Complementarias sueltas: `homelab-security-hardening` (postura), `homelab-system-troubleshooting` (caídas/discos/GPU).