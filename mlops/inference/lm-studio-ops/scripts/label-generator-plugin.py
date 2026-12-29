#!/usr/bin/env python3
"""Give an LM Studio generator plugin a free-form display label.

Usage (as root, LM Studio closed):
  sudo python3 label-generator-plugin.py --id openvino/qwen3-30b-a3b-instruct-2507-int4-ov \
      --label "OPENVINO - Qwen3-30B-A3B-Instruct-2507-int4-ov - 26.6 tok/s"

The identifier (<owner>/<name>) must already match the plugin directory, which
must be a lowercase slug. Patching only changes what is rendered; the id sent
to the upstream endpoint stays intact. Idempotent: re-running re-applies the
patch after an LM Studio update. Original bundle kept as main_window.js.orig.bak.
"""
import argparse
import os
import re
import shutil
import sys

BUNDLE = "/opt/LM-Studio/resources/app/.webpack/renderer/main_window.js"
BAK = BUNDLE + ".orig.bak"
SIDEBAR = 'void 0!==z?z.identifier:B?.identifier??k("chat:modelLoaderPlaceholder")'


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True, help="plugin identifier, e.g. owner/name")
    ap.add_argument("--label", required=True, help="text to show in the UI")
    ap.add_argument("--bundle", default=BUNDLE)
    a = ap.parse_args()

    src = open(a.bundle, encoding="utf-8", errors="ignore").read()
    if not os.path.exists(BAK):
        shutil.copy2(a.bundle, BAK)
        print("backup:", BAK)
    else:
        src = open(BAK, encoding="utf-8", errors="ignore").read()
        print("patching from pristine backup")

    # 1) every jsx children:<var>.identifier} render site
    pat = re.compile(r"children:([A-Za-z_$][\w$]*)\.identifier\}")
    n1 = len(pat.findall(src))
    src = pat.sub(
        lambda m: 'children:%s.identifier==="%s"?"%s":%s.identifier}'
        % (m.group(1), a.id, a.label, m.group(1)),
        src,
    )

    # 2) sidebar / chat header selector
    n2 = src.count(SIDEBAR)
    src = src.replace(
        SIDEBAR,
        'void 0!==z?(z.identifier==="%s"?"%s":z.identifier):'
        '(B&&B.identifier==="%s"?"%s":(B?.identifier??k("chat:modelLoaderPlaceholder")))'
        % (a.id, a.label, a.id, a.label),
    )

    if not (n1 or n2):
        print("no known render sites found — bundle layout changed, inspect manually", file=sys.stderr)
        return 1
    open(a.bundle, "w", encoding="utf-8").write(src)
    print("patched: %d label sites, %d header sites" % (n1, n2))
    print("restart LM Studio, then verify both the picker list and the chat header")
    return 0


if __name__ == "__main__":
    sys.exit(main())
