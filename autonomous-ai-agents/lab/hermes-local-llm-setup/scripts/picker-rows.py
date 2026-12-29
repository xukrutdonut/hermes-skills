#!/usr/bin/env python3
"""Print the rows Hermes' /model picker would show, without opening the TUI.

Run with ANY python3: the script re-execs itself with Hermes' bundled interpreter
(the one `~/.local/bin/hermes` execs), because the repo imports ruamel.yaml and the
system python usually lacks it. Rows come from `providers:` + `custom_providers:`
plus credential-backed built-ins, so this doubles as the before/after check when
pruning the menu.
"""

import glob
import os
import sys

HERMES_HOME = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes")
REPO = os.environ.get("HERMES_REPO") or os.path.join(HERMES_HOME, "hermes-agent")


def bundled_python():
    candidates = sorted(glob.glob(os.path.join(HERMES_HOME, "tools", "python-*", "bin", "python3")), reverse=True)
    for path in candidates:
        if os.access(path, os.X_OK):
            return path
    return None


if not os.environ.get("_PICKER_ROWS_REEXEC"):
    py = bundled_python()
    if py and os.path.realpath(py) != os.path.realpath(sys.executable):
        env = dict(os.environ, _PICKER_ROWS_REEXEC="1", HERMES_HOME=HERMES_HOME, HERMES_REPO=REPO)
        os.execve(py, [py, "-I", os.path.abspath(__file__)], env)

os.environ.pop("PYTHONHOME", None)
os.environ.pop("PYTHONPATH", None)
sys.path.insert(0, REPO)
os.environ["HERMES_HOME"] = HERMES_HOME

import hermes_bootstrap  # noqa: E402,F401  (must precede hermes_cli imports)
from hermes_cli.inventory import load_picker_context  # noqa: E402
from hermes_cli.model_switch import list_authenticated_providers  # noqa: E402


def model_id(m):
    return m if isinstance(m, str) else (m.get("id") or m.get("name"))


ctx = load_picker_context()
print(f"current: {ctx.current_provider} | {ctx.current_model}")
print(f"excluded: {ctx.excluded_providers or []}")

rows = list_authenticated_providers(
    current_provider=ctx.current_provider,
    current_base_url=ctx.current_base_url,
    current_model=ctx.current_model,
    user_providers=ctx.user_providers,
    custom_providers=ctx.custom_providers,
    excluded_providers=ctx.excluded_providers or [],
    for_picker=True,
)
for row in rows:
    models = [model_id(m) for m in (row.get("models") or [])]
    print(
        f"{str(row.get('slug')):24} user={str(bool(row.get('is_user_defined'))):5} "
        f"n={len(models):3} url={row.get('api_url') or '-'}  {models[:3]}"
    )
print(f"\n{len(rows)} rows")
