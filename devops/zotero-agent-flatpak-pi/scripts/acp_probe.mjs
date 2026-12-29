// Probe the pi-acp bridge exactly as the Zotero Agent plugin does.
// usage: node acp_probe.mjs <path-to-pi-acp/dist/index.js> <cwd>
// Run it INSIDE the sandbox: flatpak run --command=sh org.zotero.Zotero -c 'node ...'
import { spawn } from "node:child_process";

const bridge = process.argv[2];
const cwd = process.argv[3];
const child = spawn(process.execPath, [bridge], { cwd, stdio: ["pipe", "pipe", "pipe"] });

let buf = "";
const replies = new Map();
child.stdout.on("data", (d) => {
  buf += d.toString();
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i).trim();
    buf = buf.slice(i + 1);
    if (!line) continue;
    let msg;
    try { msg = JSON.parse(line); } catch { continue; }
    if (msg.id && replies.has(msg.id)) { replies.get(msg.id)(msg); replies.delete(msg.id); }
  }
});
child.stderr.on("data", (d) => process.stderr.write("STDERR: " + d.toString()));
child.on("exit", (c) => console.log("bridge exited", c));

function rpc(id, method, params) {
  return new Promise((resolve) => {
    replies.set(id, resolve);
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  });
}

const init = await rpc(1, "initialize", { protocolVersion: 1, clientCapabilities: {} });
console.log("initialize:", init.error ? "ERROR " + JSON.stringify(init.error) : "ok " + JSON.stringify(init.result?.agentInfo ?? {}).slice(0, 160));
const s = await rpc(2, "session/new", { cwd, mcpServers: [] });
if (s.error) {
  console.log("session/new ERROR:", JSON.stringify(s.error).slice(0, 300));
} else {
  const co = (s.result.configOptions || []).find((c) => c.id === "model");
  console.log("session/new ok - current:", co?.currentValue);
  console.log("options:", (co?.options || []).map((o) => o.value).join(", "));
}
child.kill();
process.exit(0);
