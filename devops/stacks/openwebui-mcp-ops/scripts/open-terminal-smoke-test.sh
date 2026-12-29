#!/usr/bin/env bash
# Smoke test de la imagen open-terminal:tools. Ejecutar en el host docker.
# Uso: ./open-terminal-smoke-test.sh [contenedor] [puerto]
set -uo pipefail

CTR=${1:-open-terminal}
PORT=${2:-8003}
API=http://127.0.0.1:${PORT}
KEY=$(docker inspect "$CTR" --format '{{range .Config.Env}}{{println .}}{{end}}' \
      | sed -n 's/^OPEN_TERMINAL_API_KEY=//p')

say() { printf '\n=== %s ===\n' "$1"; }

say "imagen / contenedor"
docker inspect "$CTR" --format '{{.Config.Image}} | started {{.State.StartedAt}}'

say "pip / python"
docker exec "$CTR" sh -lc 'command -v pip pip3 python3; pip --version; python3 -m pip --version'

say "paquetes clave"
docker exec "$CTR" sh -lc 'python3 - <<EOF
mods = ["openai","anthropic","mcp","fastmcp","litellm","pydantic_ai","smolagents","langchain","langgraph","tiktoken","datasets","huggingface_hub","duckdb","polars","pandas","numpy","scipy","sklearn","matplotlib","sqlalchemy","faiss","pypdf","pdfplumber","docx","pptx","openpyxl","trafilatura","bs4","httpx","requests","pytest","ruff","uv"]
import importlib
bad = []
for m in mods:
    try:
        importlib.import_module(m)
    except Exception as e:
        bad.append(f"{m}: {type(e).__name__}: {e}")
print(f"OK {len(mods)-len(bad)}/{len(mods)}")
for b in bad:
    print("FAIL", b)
EOF'

say "CLIs"
docker exec "$CTR" sh -lc 'for c in git curl jq rg fd bat tree sqlite3 psql ssh rsync gh node npm npx tsc tsx pnpm uv pipx make gcc cmake htop tmux shellcheck; do printf "%-12s %s\n" "$c" "$(command -v "$c" || echo MISSING)"; done'

say "API /execute (como usuario app, no como root)"
curl -s -m 60 -X POST "$API/execute?wait=30" \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"command":"whoami; pwd; python3 -m pip --version; python3 -c \"import openai, fastmcp, pandas; print(openai.__version__)\"; npm ls -g --depth=0 2>/dev/null | head -12"}'
printf '\n'
