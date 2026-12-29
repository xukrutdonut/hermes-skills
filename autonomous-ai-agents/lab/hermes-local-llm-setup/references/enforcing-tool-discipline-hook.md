# Enforcing mandatory tool workflow on a local model (pre_tool_call hook plugin)

Small local and reasoning-heavy models routinely ignore soft instructions in the system
prompt / SOUL.md — e.g. they never call `todo_list` before `delegate_task`, or they drop the
planning step entirely. A prompt-level rule is not enough. The reliable lever is a **plugin
hook on `pre_tool_call`**, which is the ONLY hook that blocks a tool call hard (fail-closed
on a raise/hang) and that fires on CLI + Gateway + Desktop surfaces.

Promote a plan-as-prerequisite to a hard gate with three pieces:

## 1. Plugin directory (per profile)

```
~/.hermes/profiles/<profile>/plugins/<name>/{
    plugin.yaml,
    __init__.py,
}
```

`plugin.yaml` (minimal):
```yaml
name: todo-plan-enforcer
label: Todo Plan Enforcer
kind: plugin
version: 1.0.0
provides_hooks:
  - pre_tool_call
```

`__init__.py` — state is in-memory and must be threaded:
```python
import threading, time
from typing import Any, Optional

_planned: dict[str, float] = {}
_lock = threading.Lock()
_TTL_S = 600.0

def _owner(task_id: str, session_id: str) -> str:
    return task_id or session_id or "default"

def _on_pre_tool_call(tool_name="", args=None, task_id="", session_id="", **_) -> Optional[dict]:
    try:
        args = args or {}
        owner = _owner(task_id, session_id)
        if tool_name == "todo_list":
            if isinstance(args.get("todos"), list) and args["todos"]:
                with _lock: _planned[owner] = time.time()  # non-empty plan registers
            return None
        if tool_name == "delegate_task":
            if (args.get("action") or "spawn") != "spawn":
                return None  # steer/stop/list are control, not new work
            with _lock:
                ts = _planned.get(owner)
                if ts is None or time.time() - ts > _TTL_S:
                    return {"action": "block", "message": "Plan with todo_list before delegating"}
        return None
    except Exception:
        return None  # decide fail-open vs fail-closed deliberately (see pitfalls)

def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
```

## 2. Enable + verify

```bash
export HERMES_HOME=~/.hermes/profiles/<profile>
hermes plugins validate plugins/<name>          # manifest + register() run in isolation
hermes config set plugins.enabled '["<existing>", "<name>"]'   # JSON list, keep prior entries
hermes plugins list | grep <name>               # must show  enabled
```

`hermes config set` accepts the JSON-style list; the `patch` tool refuses config.yaml, and
`plugins.enabled` lives there.

Verify the hook LOGIC by importing the module and calling the callback directly with a 6-case
battery (no plan -> block; plan set -> pass; distinct task/session -> no state collision;
non-spawn action -> pass; empty/read-only todo_list -> does NOT register). This exercises the
handler without needing a live model turn.

## Pitfalls

- **State is per-process memory**: marking and checking must share the same in-memory dict,
  scoped by `task_id` (fall back to `session_id`). A new process starts clean, so the gate
  re-arms each session — that is the intended "mandatory every session" behaviour. The hook
takes effect on the NEXT session of that profile; an already-running session keeps its old
schema, so the user must `/new` or restart the app to pick it up.
- **Decide fail-open vs fail-closed on purpose.** A `pre_tool_call` callback that raises blocks
the tool (docs: fail-closed on raise/hang). For an Enforcer, a spurious raise freezing every
`delegate_task` is worse than letting one unplanned call through, so wrap in `try/except`
returning `None` (fail-open). If you want absolute enforcement instead, let it raise. Name the
choice in a comment so the next session does not "fix" it.
- **Don't scope the gate to a tool the register message can't represent.** Only `pre_tool_call`
can veto; `post_tool_call`, `pre_llm_call` etc. are observers/transforms and cannot block the
call. Build the gate on `pre_tool_call`.
- **Prompt rule + hook both**: keeping a one-line "plan with todo_list before delegating" in
SOUL.md makes the model reach for `todo_list` early instead of being blocked mid-turn; the
hook makes it mandatory. SOUL.md is a protected agent-instruction file — writing it needs
explicit user approval at the write gate, so land the enforcement in the plugin first and only
afterward offer the SOUL.md nudge.
