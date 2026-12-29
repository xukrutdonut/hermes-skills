# "apt-fast error" is usually a half-configured package, not apt-fast


apt-fast is a thin wrapper over apt-get and can exit 0 on `update` while the
real breakage sits one layer down in dpkg. Never debug apt-fast first;
reproduce and then look underneath:

```bash
sudo apt-fast update; echo "EXIT=$?"    # capture the exit code, not just the tail
sudo dpkg --audit                        # half-configured / half-installed packages
sudo apt-get -s upgrade | tail -5        # "N not fully installed or removed"
```

- If `dpkg --audit` names a package, get the TRUE error by re-running its
  postinst directly (`sudo dpkg --configure <pkg>`), instead of trusting the
  generic apt message. `dpkg --configure -a` alone hides which hook failed.
- **A DKMS hook aborting a kernel postinst is the classic cause** on RPi /
  homelab nodes carrying out-of-tree modules. Signature: `Setting up
  linux-image-<kver> ... /etc/kernel/postinst.d/dkms: ... Error! Installation
  aborted.` + `Autoinstall on <kver> failed for module(s) <mod>`. It happens
  when the module file already exists in `/lib/modules/<kver>/updates/dkms/`
  but the DKMS DB only records it as `built`, not `installed` (typically from
  a manually copied `.ko`): dkms then refuses to install over it without
  `--force`. Repair the state, don't touch apt:

  ```bash
  /usr/sbin/dkms status                       # find "<mod>/<ver>, <kver>: built"
  sudo /usr/sbin/dkms install --force <mod>/<ver> -k <kver>
  sudo dpkg --configure -a                    # postinst now completes
  sudo dpkg --audit                          # must be silent
  ```

  Use the absolute `/usr/sbin/dkms` path — a non-login SSH shell can report
  `dkms: command not found` while the postinst hook finds it fine, which
  sends you chasing a nonexistent missing package.
- **Distinguish a real error from noise after the fix**: "N packages kept
  back" is not a failure. Confirm it by checking `apt-mark showhold` returns
  nothing (no holds) and that the simulate run prints no `E:` / `W:` / `dpkg:
  error` lines. Close with `apt-fast update` (exit 0) plus
  `apt-fast upgrade -s` clean — do not run the real upgrade on the user's
  host unless asked.
