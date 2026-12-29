#!/usr/bin/env python3
"""
MCP server template: wrap a local REST API as stdio MCP tools for Hermes.

Copy this file, rename the server, and add @mcp.tool() functions that call
your backend's REST endpoints. Install the mcp package first: pip install mcp.

Usage:
    hermes mcp add my-server --command python3 --args /path/to/this-script.py
    echo "Y" | hermes mcp add my-server --command python3 --args /path/to/this-script.py

Register with Hermes (non-interactive):
    echo "Y" | hermes mcp add my-server --command python3 --args /path/to/this-script.py

Test:
    hermes mcp test my-server
"""
import json
import os
import urllib.request
import urllib.parse
from mcp.server.fastmcp import FastMCP

# ── Configuration ──────────────────────────────────────────────────────
# Hermes passes only filtered env vars to stdio subprocesses (PATH, HOME,
# USER, LANG, etc.). To pass custom env vars like API keys or backend URLs,
# set them in config.yaml:
#   hermes config set mcp_servers.my-server.env.BACKEND_URL "http://..."
BACKEND_URL = os.environ.get("BACKEND_URL", "http://127.0.0.1:8000")
TIMEOUT = int(os.environ.get("MCP_TIMEOUT", "60"))

mcp = FastMCP("my-service")


# ── HTTP helpers (stdlib urllib — no external deps) ────────────────────
def _get(path: str, params: dict = None) -> str:
    """GET request to the backend, return response body as string."""
    url = f"{BACKEND_URL}{path}"
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
        return resp.read().decode()


def _post(path: str, body: dict) -> str:
    """POST request to the backend with JSON body, return response as string."""
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"{BACKEND_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode()


# ── Tools ──────────────────────────────────────────────────────────────
# Each @mcp.tool() function becomes an MCP tool named `my_service_<func_name>`.
# Write clear docstrings — Hermes uses them to decide when to call the tool.

@mcp.tool()
def search(query: str, k: int = 10) -> str:
    """Search the backend semantically and return relevant results.

    Args:
        query: Natural language search query
        k: Number of results to retrieve (default 10)

    Returns:
        JSON string with results array containing text and metadata
    """
    return _get("/api/search", {"query": query, "k": k})


@mcp.tool()
def health() -> str:
    """Check if the backend service is healthy and responsive.

    Returns:
        JSON string with health status
    """
    return _get("/health")


@mcp.tool()
def list_items(authors: str = None, titles: str = None) -> str:
    """List/search items in the backend by metadata.

    Args:
        authors: Comma-separated author names to filter by
        titles: Comma-separated title keywords to filter by

    Returns:
        JSON string with matching items
    """
    return _get("/api/search_items", {"authors": authors, "titles": titles})


@mcp.tool()
def stats() -> str:
    """Get indexing/collection statistics from the backend.

    Returns:
        JSON string with counts and configuration info
    """
    return _get("/api/stats")


# ── Entry point ────────────────────────────────────────────────────────
if __name__ == "__main__":
    mcp.run(transport="stdio")