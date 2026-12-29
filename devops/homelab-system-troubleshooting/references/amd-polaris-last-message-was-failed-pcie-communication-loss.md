# AMD Polaris "last message was failed" — PCIe Communication Loss

> Movido desde `SKILL.md` el 2026-12-18 (aligerado, skill-purge).
> Las reglas always-on y el puntero siguen en SKILL.md.


The Polaris RX 480 can lose PCIe communication mid-operation, emitting
this kernel message every ~6 seconds for over a minute before the GPU
reset that hangs the system:

```
amdgpu 0000:01:00.0: last message was failed ret is 0
```

This is a DISTINCT failure mode from ring timeout, D-state device-lost,
and DMAR/MGAW panics. The GPU is not timing out on a ring — it is
losing the ability to communicate over PCIe at all. The message appears
in `dmesg` / `journalctl -k` but does NOT contain "ring", "timeout", or
"reset", so watchdog patterns that only grep for those words will miss
it entirely.

The watchdog must grep for `amdgpu.*last message was failed` in its
`check_ring_timeout` function. After 3 consecutive occurrences, the
watchdog should remove the GPU from the PCIe bus
(`echo 1 > /sys/bus/pci/devices/0000:01:00.0/remove`) as a last resort
to prevent the kernel's GPU reset from hanging the system.

### Pitfall: docker exec always fails during GPU reset — use docker stop

When the GPU is in reset, `docker exec` into a container that uses the
GPU ALWAYS fails with `OCI runtime exec failed: setns: exit status 1`.
A watchdog that tries `docker exec` to kill processes or unload models
wastes critical seconds before falling through to `docker stop`. The
correct approach is to call `docker stop --time=5` IMMEDIATELY — it
uses cgroup signaling from the host daemon side and does NOT need to
enter the container's namespaces.

### Pitfall: bash subshell cannot modify parent variables

A cooldown pattern like `(sleep 60 && echo "flag=false" > /dev/null 2>&1) &`
does NOT modify the parent process's variable — the subshell writes to
/dev/null. Use timestamp-based cooldowns instead: store `last_action_time`
and compare `$(date +%s) - last_action_time >= cooldown_seconds`.

See `references/amdgpu-watchdog-v53-last-message-failed.md` for the
full v5.3 fix, the hang sequence, and the three bugs corrected.

