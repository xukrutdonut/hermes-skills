# Node repeatedly drops off the LAN / Docker Swarm

## Symptom

A node (typically DietPi on Raspberry Pi) becomes unreachable, then comes back
after a reboot. From a Docker manager it shows `Ready/Active` again once up, so
the symptom looks like "the node keeps crashing" but the machine often never
rebooted.

## Diagnosis, in this order

1. Confirm whether the host really rebooted or only lost the network:
   `uptime -s`, `who -b`, `journalctl --list-boots | tail -5`,
   `dmesg -T | head -3`. Compare the last journal line of the previous boot
   with the boot time:
   `journalctl -b -1 --no-pager -n 10 -o short-iso`.
   A clean reboot shows `Stopped`/`Unmounting`/`Reached target Shutdown`;
   a hard reset/power loss shows nothing — the log just stops.
2. Prove unclean shutdown vs. clean: at the current boot look for ext4
   `recovery required on readonly filesystem` / `deleted orphan inode` and
   `FAT-fs (mmcblk0p1): Volume was not properly unmounted`.
   `vcgencmd get_throttled` returns 0x0 after boot, so it CANNOT tell you about
   a past undervoltage event — do not treat 0x0 as proof the PSU is fine.
3. If the machine did NOT reboot, the failure is network-only. Grep the last
   boot for `docker` peer failures:
   `journalctl -b -1 --no-pager | grep -iE "network is unreachable|eth0|dhcp|carrier"`.
   `dial tcp <manager>:2377: connect: network is unreachable` repeating right
   before the log ends = eth0 lost its address/route.
4. Find who really owns the address. Classic cause on DietPi: an orphan
   `dhclient` left over from an `iface eth0 inet dhcp` stanza (often in
   `/etc/network/interfaces.d/*.conf` *in addition to* the static stanza in
   `/etc/network/interfaces`). The daemon renews the lease, and on
   expire/flush it removes the IP. `pgrep -a dhclient`, check
   `/run/network/ifstate*`, `/var/lib/dhcp/*.leases`, and
   `grep -nE "EXPIRE|flush|deconfig" /sbin/dhclient-script`.
   Note: without `resolvconf` installed nothing restores `/etc/resolv.conf`
   after those hooks either.

## Fix (static IP, single owner)

```sh
pkill -x dhclient
ip addr flush dev eth0
rm -f /run/network/ifstate.eth0 /var/lib/dhcp/dhclient.eth0.leases
mv /etc/network/interfaces.d/eth0.conf /root/eth0.conf.dhcp.bak   # kill the duplicate dhcp stanza
# /etc/network/interfaces keeps the single static stanza (address/gateway)
systemctl reset-failed ifup@eth0; systemctl start ifup@eth0
printf 'nameserver <dns1>\nnameserver <dns2>\n' > /etc/resolv.conf && chattr +i /etc/resolv.conf
```

`ifup@eth0` being `active (exited)` with `status=0/SUCCESS` and `static` is the
healthy end state. `chattr +i` makes later attempts to rewrite resolv.conf fail
with `Operation not permitted` — that is expected, the content is already right.

## Make the next outage diagnosable

A crash canary is only useful if it actually runs — verify it, don't assume:

- `cat /etc/cron.d/crash-canary`, then `grep -q canary /etc/cron.d/crash-canary`
  AND confirm the script path in it exists. A cron entry pointing at a missing
  script fails silently for weeks.
- The canary must write LOCALLY FIRST (`/var/lib/canary`, on the SD, not tmpfs)
  and only then copy to the NAS, otherwise a network outage erases the evidence.
- Record `boot_id` in every heartbeat; a changed `boot_id` between two
  heartbeats is the actual reboot signal. Also append a dmesg tail per beat:
  `journalctl` rotates, dmesg snapshots do not.
- Distinguish clean reboot from crash with a shutdown unit
  (`DefaultDependencies=no`, `Before=shutdown.target`, `ExecStop` writes a
  `.clean_shutdown` marker). No marker + changed boot_id = crash/power loss.
- Keep `/var/log` off tmpfs (`Storage=persistent`), otherwise every crash wipes
  the journal. A journal cannot flush during a hard reset, so the tail of the
  crashing boot is often genuinely lost — the dmesg snapshot is the fallback.
- `systemctl mask serial-getty@<tty>.service` when a `console=serial0` kernel
  cmdline pulls a getty for a UART that does not exist (`Timed out waiting for
  device dev-ttyS0.device` + ~90 s boot delay). Masking stops the pull without
  touching the boot cmdline.
