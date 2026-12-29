---
name: agents-lab
description: Gateway de las skills de tooling de agentes Hermes (MCP servers, config, web extract). Usa cuando una tarea de configuración de agentes no encaje en hermes-agent.
---

# Agents Lab — gateway

Índice en `autonomous-ai-agents/lab/`. Carga con `skill_view(name)` solo la que corresponda.

| Skill | Cuándo |
|---|---|
| hermes-local-llm-setup | ajustar perfiles Hermes para inferencia local |
| hermes-mcp-servers | envolver APIs REST locales como servidores MCP stdio |
| pi-coding-agent-config | agentes pi: configurar, arreglar loops, hangs, lentitud, prompts |
| hermes-web-extract-backends | cuando web_extract dice que su backend no puede extraer |