#!/usr/bin/env python3
"""Lee el SHM del conductor tier2 y dice si el worker está vivo y procesando.

Uso (dentro del container neuralsplice):
  docker cp tier2-shm-probe.py neuralsplice:/tmp/ && \
  docker exec neuralsplice sh -c 'cd /opt/neuralsplice/layer-splice/tier2-ane && \
    /opt/venv/bin/python3 /tmp/tier2-shm-probe.py /dev/shm/conductor.shm'

No te fíes de tier1_polls_total / tier1_advisories_applied: el door Zig no los
incrementa (salen 0 aunque consulte el advisory en cada paso). La prueba de que
el conductor trabaja: telem_seq y advisory_seq suben con las peticiones y
tier2_inferences_total > 0.
"""
import sys

from tier2_ane.shm_bridge import Tier2ShmClient

path = sys.argv[1] if len(sys.argv) > 1 else "/dev/shm/conductor.shm"
c = Tier2ShmClient.open(path)
r = c._reg
h, t, a, s = r.header, r.telemetry, r.advisory, r.stats
print(f"magic=0x{h.magic:x} abi={h.abi_version} flags={h.flags} worker_online={bool(h.flags & 1)}")
print(f"telem_seq={t.telem_seq} latest_step={t.latest_step} valid_steps={t.valid_steps} misses={t.misses}")
print(
    f"adv_seq={a.advisory_seq} issued_step={a.issued_step} until={a.valid_until_step} "
    f"ane_us={a.ane_exec_us:.1f} action={a.preemptive_action} moe_k={a.recommended_moe_k} "
    f"backend_kind={a.backend_kind} epoch={a.worker_alive_epoch}"
)
print(
    f"inf_total={s.tier2_inferences_total} ane_jobs={s.tier2_ane_jobs_total} "
    f"polls={s.tier1_polls_total} applied={s.tier1_advisories_applied} "
    f"stale={s.tier1_stale_fallbacks} torn={s.tier1_torn_fallbacks}"
)
