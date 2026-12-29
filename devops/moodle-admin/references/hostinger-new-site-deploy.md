# Fresh Moodle deploy on Hostinger shared hosting

Verified 2026-11 on `opopuntos.com` (same Hostinger account that serves `moodle.neuropedialab.org`).
Hostinger shared = no root (PHP/MySQL/FTP/SSH only); nothing below needs root.

## Get the Moodle source — download.moodle.org is unreliable

- `curl -L https://download.moodle.org/download.php/...tgz` returns a ~48 KB HTML
  "Starting download" page that never starts (JS-gated, Cloudflare), and the
  redirect target `packaging.moodle.org` 404s/403s from the server. Do not guess
  `stableXXX/latest.tgz` paths — `stable503/latest.tgz` 404s even when 503 is the
  current major. Find the TRUE current stable branch/URL from the raw markdown at
  `download.moodle.org/releases/latest/` (it lists exact branch names and files).
- Reliable route: clone the official GitHub mirror, depth 1, the MOODLE_*_STABLE
  branch:

  ```bash
  git clone --depth 1 --branch MOODLE_503_STABLE https://github.com/moodle/moodle.git <dir>
  ```

  `git.moodle.org` over https fails with "repository not found" — use GitHub.
  A fresh 5.x clone is ~750 MB including `.git` / ~67k files.

## Check the PHP the domain ACTUALLY serves

- Hostinger's global selector (`~/.cl.selector/defaults.cfg`) says `php = 8.5`,
  but a per-domain vhost may run another version — the default file is NOT the
  truth for a given domain. Moodle 5.3 requires PHP >= 8.3 (check the repo's
  `composer.json` `"php": ">=8.3.0"`); supported is 8.3/8.4, not 8.5.
- Prove it with a probe file, then DELETE it:

  ```bash
  echo '<?php echo PHP_VERSION;' > public_html/phpcheck.php
  curl -s https://<domain>/phpcheck.php   # opopuntos.com served 8.3.37 with default 8.5
  rm -f public_html/phpcheck.php
  ```

## Filesystem layout

- `domains/<domain>/` appears only after the domain is ACTIVATED in hPanel (add
  site/domain). DNS resolving to `dns-parking.com` IP just means registered/parked
  — a registered domain that does not exist under `domains/` is NOT servable.
- Layout: `domains/<domain>/DO_NOT_UPLOAD_HERE` + `public_html/`. Move the clone
  into `public_html/` WITHOUT `.git` (`mv` with `shopt -s dotglob`, then
  `rm -rf .git`) or you carry ~400 MB of history into the docroot.
- Put `moodledata` OUTSIDE `public_html` (sibling dir, e.g. `domains/<domain>_data`),
  chmod 750, so runtime files are never web-served.

## Database — hPanel only, credentials are generated

- SSH MySQL users CANNOT create databases: `CREATE DATABASE`/`CREATE USER` return
  no error (statement echoed back) but nothing persists, and `SELECT ... FROM
  mysql.user` is access-denied. Do not interpret the echoed statement as success.
- Every hPanel-created DB gets its OWN generated user/password
  (`u691704582_xxx`). You cannot guess the pattern or reuse another DB's
  credentials: `SHOW DATABASES` with one DB's user shows only that schema.
- Ask the user for the hPanel-generated **name / user / password** (they are
  shown once at creation); put them in `config.php` and verify with THAT user
  before installing.

## Install

- Write `config.php` from `config-dist.php`: `dbtype = mariadb`, `dbhost =
  127.0.0.1`, `wwwroot = https://<domain>`, `dataroot` = the outside-path dir.
- Install by CLI (`php admin/cli/install.php` with scheme/host args) or the web
  installer; verify with a real page load (HTTP 200) AND a query with the DB
  user, not just an exit code of 0.
