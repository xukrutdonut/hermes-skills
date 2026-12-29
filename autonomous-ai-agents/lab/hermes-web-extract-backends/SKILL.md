---
name: hermes-web-extract-backends
category: devops
description: Use when web_extract says its backend cannot extract.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [hermes, web-extract, searxng, config]
    related_skills: [hermes-agent, funding-call-monitor]
---

# Separar backends de búsqueda y extracción en Hermes

## Cuándo usar

`web_extract` falla con «<backend> is a search-only backend and cannot extract URL content», o
un servidor SearXNG propio funciona para buscar pero no para leer páginas.

`web.backend` se aplica a **ambas** capacidades. Un backend sin extracción (SearXNG, ddgs,
brave_free, openai_native, xai) provoca `... is a search-only backend and cannot extract
URL content` y **no cae** a otro proveedor: el resolver ve el backend configurado y devuelve
error tipificado en vez de hacer fallback.

## Diagnóstico

```bash
hermes -p "$profile" config get web
```

Para el perfil por defecto, omite `-p "$profile"` en todo el procedimiento. Si solo hay `backend: searxng`, la extracción queda fijada a SearXNG.

## Arreglo

Fijar capacidades por separado (editar `~/.hermes/config.yaml` con `patch`/`write_file` está
bloqueado a propósito: usar `hermes config set`):

```bash
hermes -p "$profile" config set web.search_backend searxng
hermes -p "$profile" config set web.extract_backend parallel
# Este ejemplo supone que no hay otros niveles que conservar en provider_tier.
hermes -p "$profile" config set web.provider_tier '{"parallel": "free"}'
```

Backends con extracción: `exa`, `parallel`, `firecrawl`, `keenable`, `tavily`, `perplexity`.
Sin API key existe una capa *keyless* (anónima) para exa/parallel/firecrawl/keenable.

## Elegir cuál funciona antes de fijarlo

Probar los cuatro keyless contra una página real:

```python
import plugins.web.keyless_mcp as k          # desde el repo: ~/.hermes/hermes-agent
for v in ("exa", "parallel", "firecrawl", "keenable"):
    print(v, getattr(k, f"{v}_extract_keyless")([URL])[0].get("content", "")[:80])
```

Ejecuta la sonda con el intérprete y entorno del lanzador de Hermes. Compara el cuerpo recuperado con un fragmento conocido de la página objetivo; que devuelva título o HTTP 200 no demuestra que haya extraído el texto. Para un servicio externo usa solo URLs públicas adecuadas; no envíes URLs internas o privadas a la capa keyless.

Después del cambio, ejecuta `hermes -p "$profile" -z 'Usa web_extract para leer https://www.iana.org/domains/reserved y explica para qué se reserva example.com.' --usage-file "$audit_dir/web.json"`. Confirma un mensaje `tool` de `web_extract` con el cuerpo en el `state.db` del perfil (busca el `session_id` del JSON); una respuesta correcta puede salir de memoria.

## Cambios de config se ven sin reiniciar

`_load_web_config()` lee `config.yaml` en cada llamada, así que `web_extract` responde tras el
`hermes config set` en la misma sesión.

## Búsqueda keyless: análisis y vendor directo

Cuando el ring de `search_with_failover('exa', q)` levante una excepción de importación en
un vendor de extracción (p. ej. firecrawl por un módulo ausente), los resultados de exa
suelen haberse impreso antes de que rompa: no asumas fallo total. Para saltar el problema,
llama al vendor concreto directamente:

```python
import plugins.web.keyless_mcp as k
r = k.exa_search_keyless(q, 6)
items = r["data"]["web"]   # NUNCA r["web"] / r.get("web", r): el dict real anida en r["data"]["web"]
```

`r["data"]["web"]` es la clave correcta; confundirla en el parseo devuelve el primer título
o una lista vacía según la estructura. Los títulos/URLs viven en cada item (`item["title"]`, `item["url"]`).
Para leer páginas usa `k.parallel_extract_keyless([url])` y coge `r[0]["content"]`.

## Si web_extract sigue sin servir contenido

`curl`/`requests` en el terminal funciona para HTML público y es más barato que un navegador.
Para páginas JS-renderidas, `browser_exec` con `js(...)`. Las webs de la Generalitat
(`*.san.gva.es`, `fundanetsuite.com`) sirven cadenas TLS incompletas: `curl -k`, o en requests
reintentar con `verify=False` tras `SSLError`.
