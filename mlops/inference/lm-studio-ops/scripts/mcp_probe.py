#!/usr/bin/env python3
"""Probe an MCP server end to end: tools/list, then optionally a tools/call.

Usage:
    mcp_probe.py <url>                      # list tools
    mcp_probe.py <url> <tool> '<json args>' # call a tool

<url> may be an SSE endpoint (http://host:port/sse) or a streamable-HTTP one
(http://host:port/mcp). Both transports are tried, SSE first, because that is
what the ia-services stack exposes. Exit code 1 on failure, so a shell caller
can branch on it.
"""
import json
import queue
import sys
import threading
import time
import urllib.request

TIMEOUT = 60


def _sse_connect(url):
    q = queue.Queue()
    resp = urllib.request.urlopen(
        urllib.request.Request(url, headers={"Accept": "text/event-stream"}),
        timeout=20,
    )

    def reader(r):
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                q.put(line[5:].strip())

    threading.Thread(target=reader, args=(resp,), daemon=True).start()
    endpoint, deadline = None, time.time() + 10
    while time.time() < deadline:
        try:
            msg = q.get(timeout=2)
        except queue.Empty:
            continue
        if msg.startswith("/"):
            endpoint = msg
            break
    if not endpoint:
        raise RuntimeError("no SSE endpoint event")
    post = url.split("/sse")[0] + endpoint

    def rpc(payload):
        urllib.request.urlopen(
            urllib.request.Request(
                post,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            ),
            timeout=TIMEOUT,
        ).read()

    return q, rpc


def _http_connect(url):
    q = queue.Queue()

    def rpc(payload):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        body = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("utf-8", "replace")
        for line in body.splitlines():
            if line.startswith("data:"):
                q.put(line[5:].strip())
        if body.strip().startswith("{"):
            q.put(body.strip())

    return q, rpc


def connect(url):
    for fn in (_sse_connect, _http_connect):
        try:
            q, rpc = fn(url)
            rpc({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "mcp_probe", "version": "1"},
                },
            })
            rpc({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            return q, rpc
        except Exception as exc:  # try the next transport
            last = exc
    raise SystemExit(f"cannot connect to {url}: {last}")


def wait(q, rid):
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        try:
            msg = q.get(timeout=5)
        except queue.Empty:
            continue
        try:
            obj = json.loads(msg)
        except json.JSONDecodeError:
            continue
        if obj.get("id") == rid:
            return obj
    return {"error": "timeout waiting for response"}


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    url = argv[1]
    q, rpc = connect(url)
    if len(argv) == 2:
        rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        res = wait(q, 2)
        tools = res.get("result", {}).get("tools", [])
        if not tools:
            print(json.dumps(res, ensure_ascii=False, indent=1))
            return 1
        for t in tools:
            desc = (t.get("description") or "").strip().splitlines()
            print(f"{t['name']}: {desc[0] if desc else ''}")
        print(f"\n{len(tools)} tools")
        return 0
    name = argv[2]
    args = json.loads(argv[3]) if len(argv) > 3 else {}
    rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": name, "arguments": args}})
    res = wait(q, 3)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if "result" in res else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
