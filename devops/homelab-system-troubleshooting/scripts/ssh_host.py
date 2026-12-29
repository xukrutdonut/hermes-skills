#!/usr/bin/env python3
"""pexpect password-SSH into a homelab host from the WebUI sandbox.

The Hermes WebUI terminal runs as hermeswebui in a sandbox that mounts only
/home/arkantu/workspace and /home/hermeswebui/.hermes — it does NOT see the
host's production tree (~/produccion), docker, sudo, or nvidia-smi, and `sudo`
is absent/needs interactive auth there. To do real host work (fix a systemd
unit, inspect GPU, read production configs) you must SSH to the box itself.
sshpass is broken on Khazad-dum, so use this pexpect helper with the known
sudo/ssh password.

Usage:
  python3 scripts/ssh_host.py <host-or-IP> '<remote command>'
e.g.
  python3 scripts/ssh_host.py 192.168.0.100 \
    'grep ExecStop /etc/systemd/system/ninfer-serve.service'
  python3 scripts/ssh_host.py 192.168.0.100 \
    'echo \"akelarre\" | sudo -S -k systemctl daemon-reload'

The password is injected only at the SSH password prompt via pexpect; the
remote command is passed through verbatim. Non-interactive remote sudo needs
`echo '<pass>' | sudo -S -k ...` on the remote side (send the password over
stdin, do not rely on sudo credential caching across separate SSH sessions).
"""
import sys
import pexpect

PASSWORD = "akelarre"

host = sys.argv[1]
cmd = sys.argv[2] if len(sys.argv) > 2 else "hostname; whoami"
argv = ["ssh", "-T", "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10", "-o", "NumberOfPasswordPrompts=1",
        "arkantu@" + host, cmd]
child = pexpect.spawn(argv[0], argv[1:], encoding="utf-8", timeout=120)
try:
    i = child.expect(["[Pp]assword:", pexpect.EOF, pexpect.TIMEOUT], timeout=60)
    if i == 0:
        child.sendline(PASSWORD)
        child.expect(pexpect.EOF, timeout=180)
    else:
        sys.stderr.write("NO_PASSWORD_PROMPT idx=%s\n" % i)
        sys.exit(1)
except pexpect.EOF:
    pass
sys.stdout.write(child.before or "")
sys.exit(child.exitstatus if child.exitstatus is not None else 0)
