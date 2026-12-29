# Hardware watchdog (iTCO_wdt) fed by systemd — verified recipe

Verified on Ubuntu 25.10 / kernel 7.3 (Intel Arrow Lake desktop, chipset TCO v6).
Goal: if the kernel ever stops making progress, the chipset resets the box
instead of leaving it frozen and unreachable.

## 1. systemd drop-in (regular FILE, mode 644)

`/etc/systemd/system.conf.d/watchdog-hardware.conf`

```ini
[Manager]
RuntimeWatchdogSec=60s
RebootWatchdogSec=5min
```

- `RuntimeWatchdogSec` = how long PID 1 may go without pinging before the chip
  resets. systemd pings at half the interval. 60 s keeps margin for the
  multi-second I/O stalls of a flaky SATA controller; 20 s is fine on clean
  hardware but risks a reset in the middle of boot.
- `RebootWatchdogSec` = same idea for a hung `reboot`/`kexec`.
- The chip timeout is set by systemd from this value (iTCO supports up to
  ~10 min). Confirm: `wdctl` shows `Tiempo de espera: 60 segundos`.

Install it as a file, never as a directory:

```
sudo install -m 644 -o root -g root watchdog-hardware.conf /etc/systemd/system.conf.d/watchdog-hardware.conf
sudo systemctl daemon-reexec   # re-read config; PID 1 opens /dev/watchdog0 and arms it
```

## 2. Early unit that loads the module

`/etc/systemd/system/watchdog-hw-load.service`

```ini
[Unit]
Description=Cargar iTCO_wdt (watchdog de hardware) antes de sysinit
DefaultDependencies=no
After=systemd-modules-load.service
Before=sysinit.target shutdown.target
Conflicts=shutdown.target
ConditionPathExists=!/dev/watchdog0

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/sbin/modprobe iTCO_wdt
ExecStartPost=/bin/systemctl daemon-reexec
TimeoutStartSec=30s

[Install]
WantedBy=sysinit.target
```

```
sudo systemctl daemon-reload && sudo systemctl enable watchdog-hw-load.service
```

Why not `/etc/modules-load.d/`: Ubuntu blacklists `iTCO_wdt` and
systemd-modules-load obeys the kmod deny-list (`Module iTCO_wdt is deny-listed
by kmod`). `modprobe` called by name ignores the blacklist. Do **not** leave an
`install iTCO_wdt /sbin/modprobe --ignore-install iTCO_wdt` override behind —
it is unnecessary and hides real errors.

## 3. Verification

Now (current boot):

```
systemctl is-enabled watchdog-hw-load.service     # enabled
systemctl show -p RuntimeWatchdogUSec             # 1min
ls -l /dev/watchdog0                              # exists
sudo wdctl                                        # identity iTCO_wdt, timeout = configured
sudo fuser -v /dev/watchdog0                      # PID 1 only
```

After a real reboot (the only real proof; a reboot kills an interactive agent
session, so hand it to the user or verify from another host):

```
journalctl -b | grep -iE 'itco|watchdog'
lsmod | grep iTCO_wdt
sudo wdctl
```

`ConditionResult=no` in `systemctl show watchdog-hw-load.service` while the
machine is up is expected — the device already exists, so the unit skips.

## 4. What this does not cover

- A hung compositor / GPU driver stall where PID 1 keeps running: the ping
  continues, no reset. Needs a userspace layer (GPU job watchdog, compositor
  heartbeat) or an external checker from another host.
- `kernel.panic=10` + `hardlockup_panic=1` stay useful alongside it: hard
  lockups then panic and self-reboot instead of hanging.
- Never arm the TCO by hand while testing on a live system unless you are
  feeding it: `watchdog0: watchdog did not stop!` followed by the machine
  dying ~40 s later means the timer fired (the 09:50 reboot was self-inflicted
  this way).
