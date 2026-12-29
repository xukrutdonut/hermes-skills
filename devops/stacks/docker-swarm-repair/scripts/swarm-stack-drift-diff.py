#!/usr/bin/env python3
"""Diff a docker-stack yml against live `docker service inspect` output.

Usage:
  # on the manager, dump every service of the stack as concatenated JSON
g  ssh user@mgr 'for s in $(docker service ls --format "{{.Name}}" | grep STACK); \
    do docker service inspect "$s"; done' > /tmp/svc.json
  python3 swarm-stack-drift-diff.py /tmp/svc.json STACK stack.yml

Prints OK / DIFF per service plus a name-level set difference, and exits 1 on any drift.
Compares: image, mounts (source:target[:ro]), placement constraints (whitespace-normalised),
published ports (published->target/proto/mode) and environment VARIABLE NAMES only.

Needs PyYAML (pip install pyyaml).
"""
import json
import sys

try:
    import yaml
except ImportError:
    sys.exit("missing PyYAML: pip install pyyaml")


def load_inspect(path):
    raw = open(path).read()
    dec, objs, i = json.JSONDecoder(), [], 0
    while i < len(raw):
        while i < len(raw) and raw[i] in " \n\t:\r":
            i += 1
        if i >= len(raw):
            break
        obj, i = dec.raw_decode(raw, i)
        objs.append(obj[0] if isinstance(obj, list) else obj)
    return objs


def env_names(env):
    """compose allows a dict or a list; inspect always a list of K=V."""
    if not env:
        return set()
    if isinstance(env, dict):
        return {str(k) for k in env}
    return {str(e).split("=", 1)[0] for e in env}


def norm_cons(items):
    return sorted(str(c).replace(" ", "") for c in items or [])


def yml_mounts(vols):
    out = []
    for v in vols or []:
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            # compose short form uses "source", long form also "source"; be tolerant
            src = v.get("source") or v.get("src")
            tgt = v.get("target") or v.get("dst") or v.get("destination")
            ro = ":ro" if v.get("read_only") else ""
            out.append(f"{src}:{tgt}{ro}")
    return sorted(out)


def yml_ports(ports):
    out = []
    for p in ports or []:
        if isinstance(p, str):
            pub, tgt = p.split(":")[-2:]
            out.append(f"{pub}->{tgt}/tcp/ingress")
        elif isinstance(p, dict):
            proto = p.get("protocol", "tcp")
            mode = p.get("mode", "ingress")
            pub = p.get("published", "")
            out.append(f"{pub}->{p.get('target')}/{proto}/{mode}")
    return sorted(out)


def live_view(stack):
    live = {}
    for obj in load_inspect(sys.argv[1]):
        spec = obj.get("Spec") or obj
        name = spec["Name"]
        prefix = stack + "_"
        if name.startswith(prefix):
            name = name[len(prefix):]
        cs = spec["TaskTemplate"]["ContainerSpec"]
        live[name] = dict(
            image=cs["Image"].split("@")[0],
            mounts=sorted(
                f"{m['Source']}:{m['Target']}{':ro' if m.get('ReadOnly') else ''}"
                for m in cs.get("Mounts", [])
            ),
            cons=norm_cons(spec["TaskTemplate"].get("Placement", {}).get("Constraints")),
            ports=sorted(
                f"{p.get('PublishedPort')}->{p['TargetPort']}/{p['Protocol']}/{p.get('PublishMode')}"
                for p in spec.get("EndpointSpec", {}).get("Ports", [])
            ),
            env=env_names(cs.get("Env")),
        )
    return live


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__ or "usage: swarm-stack-drift-diff.py INSPECT.json STACK stack.yml")
    stack, yml_path = sys.argv[2], sys.argv[3]
    live = live_view(stack)
    svcs = (yaml.safe_load(open(yml_path)) or {}).get("services") or {}

    bad = 0
    print(f"yml services: {len(svcs)}  live services: {len(live)}")
    if set(live) - set(svcs):
        print(f"MISSING FROM YML (would vanish on redeploy): {sorted(set(live) - set(svcs))}")
        bad += 1
    if set(svcs) - set(live):
        print(f"ONLY IN YML (never deployed): {sorted(set(svcs) - set(live))}")
        bad += 1

    for name in sorted(set(live) & set(svcs)):
        y, l = svcs[name], live[name]
        probs = []
        if y.get("image") != l["image"]:
            probs.append(f"image {y.get('image')} != {l['image']}")
        ym = yml_mounts(y.get("volumes"))
        if ym != l["mounts"]:
            probs.append(f"mounts {ym} != {l['mounts']}")
        yc = norm_cons((y.get("deploy", {}).get("placement", {}) or {}).get("constraints"))
        if yc != l["cons"]:
            probs.append(f"constraints {yc} != {l['cons']}")
        yp = yml_ports(y.get("ports"))
        if yp != l["ports"]:
            probs.append(f"ports {yp} != {l['ports']}")
        ye = env_names(y.get("environment"))
        if ye != l["env"]:
            probs.append(
                f"env only-in-yml={sorted(ye - l['env'])} only-in-live={sorted(l['env'] - ye)}"
            )
        if probs:
            bad += 1
            print("DIFF " + name + "\n      " + "\n      ".join(probs))
        else:
            print("OK   " + name)

    if bad:
        print("\nDRIFT FOUND - fix the yml before the next deploy.")
        return 1
    print("\nNo drift: yml matches the live spec.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
