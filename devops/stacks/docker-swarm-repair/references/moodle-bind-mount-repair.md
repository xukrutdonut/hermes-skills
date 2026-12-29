# Moodle Bind Mount Repair — pediatriapeset Session Transcript

## Context

- **Host**: 192.168.0.105 (raspberrypi5-2-manager, swarm leader)
- **Broken service**: `moodle-rpi-stack_moodle-pediatriapeset` (port 8003)
- **Working sibling**: `moodle-rpi-stack_moodle-neuropediatria` (port 8002)
- **Image**: `192.168.0.101:5555/moodle:5.2-complete` (same for both)
- **DB**: `moodle-db` (MariaDB 10.11), database `moodle_pediatriapeset`

## Symptoms

- Service showed `1/1` replicas, Running — no swarm-level failure.
- HTTP responses: endless 302 redirect loop between `/install.php` and `/admin/index.php?lang=en`.
- Logs showed a HeadlessChrome browser (some health-check or monitoring) also stuck in the loop.
- External access via `https://moodle.pediatriapeset.org` showed the same loop.

## Root Cause (two-part)

### Part 1: Missing core config.php files in bind mount

The bind mount at `/mnt/raid-ssd-pi-manager/glusterfs/moodle-pediatriapeset-html/brick/` was missing 10 files named `config.php` that are part of Moodle's core code (not the app config). They were likely excluded during an `rsync` or `cp` operation that used a blanket `--exclude config.php` to protect the main Moodle config.

The `APACHE_DOCUMENT_ROOT` is set to `/var/www/html/public`, so Moodle's autoloader chain requires `public/config.php` (a loader that includes `../config.php`) and `public/cache/classes/config.php` (the `core_cache\config` class). Without these, the CLI installer fails with:

```
!!! Exception - Class "core_cache\\config" not found !!!
```

### Part 2: Empty database

The database `moodle_pediatriapeset` existed in MariaDB but had 0 tables (compared to 557 in the working `moodle` database for neuropediatria). Moodle detected no tables and redirected to the installer.

## Diagnosis Steps

1. SSH'd to manager, ran `docker service ls` — service showed 1/1 Running.
2. `docker service logs` — saw the install.php <-> admin/index.php redirect loop.
3. `docker service inspect` — extracted bind mount paths, env vars, placement constraints.
4. Inspected bind mount on host — `config.php` existed at the root, but `sudo ls` of `public/` showed no `config.php` there.
5. Checked database — `SHOW DATABASES` listed `moodle_pediatriapeset`, but `SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='moodle_pediatriapeset'` returned 0.
6. **Key diff**: Ran `diff` of `find /var/www/html/public -type f` between the broken container and the working neuropediatria container. Found 10 missing files, all named `config.php`.

## The 10 Missing Files

```
config.php                                              (1032 bytes - the bootstrap loader)
cache/classes/config.php                                (21484 bytes - core_cache\config class)
lib/tests/fixtures/themes/child/config.php              (5305 bytes)
lib/tests/fixtures/themes/parent/config.php             (5800 bytes)
mod/bigbluebuttonbn/classes/local/config.php            (12597 bytes)
mod/quiz/accessrule/seb/config.php                      (1178 bytes)
theme/academi/config.php                                (6010 bytes)
theme/boost/config.php                                  (6303 bytes)
theme/classic/config.php                                (6170 bytes)
theme/moove/config.php                                  (2193 bytes)
```

All paths are relative to `/var/www/html/public/`.

## Repair Procedure

### Step 1: Copy missing files from working container

```bash
NEURO=$(docker ps --filter name=moodle-neuropediatria --format '{{.ID}}')
PEDIA_BIND=/mnt/raid-ssd-pi-manager/glusterfs/moodle-pediatriapeset-html/brick/public

MISSING_FILES=(
  "config.php"
  "cache/classes/config.php"
  "lib/tests/fixtures/themes/child/config.php"
  "lib/tests/fixtures/themes/parent/config.php"
  "mod/bigbluebuttonbn/classes/local/config.php"
  "mod/quiz/accessrule/seb/config.php"
  "theme/academi/config.php"
  "theme/boost/config.php"
  "theme/classic/config.php"
  "theme/moove/config.php"
)

for f in "${MISSING_FILES[@]}"; do
  TARGET="$PEDIA_BIND/$f"
  TARGET_DIR=$(dirname "$TARGET")
  sudo mkdir -p "$TARGET_DIR"
  docker cp "$NEURO:/var/www/html/public/$f" "/tmp/config_copy_$(basename $(dirname $f))_$(basename $f)"
  sudo cp "/tmp/config_copy_$(basename $(dirname $f))_$(basename $f)" "$TARGET"
  sudo chown www-data:www-data "$TARGET"
  rm -f "/tmp/config_copy_$(basename $(dirname $f))_$(basename $f)"
done
```

### Step 2: Verify files visible inside container

```bash
docker exec 73ccdc858080 ls -la /var/www/html/public/config.php
docker exec 73ccdc858080 ls -la /var/www/html/public/cache/classes/config.php
```

### Step 3: Install database via CLI

```bash
docker exec 73ccdc858080 php /var/www/html/admin/cli/install_database.php \
  --adminuser=admin --adminpass='Pediatr1aP3s3t2026!' --adminemail=admin@pediatriapeset.org \
  --agree-license
```

This created 545 tables in ~2 minutes on the Raspberry Pi 5. Output ended with "Installation completed successfully."

### Step 4: Verify

```bash
# Table count
docker exec $(docker ps --filter name=moodle-db --format '{{.ID}}') \
  mysql -u moodleuser -pmoodlepass123 \
  -e 'SELECT COUNT(*) FROM information_schema.tables WHERE table_schema="moodle_pediatriapeset";'
# Result: 545

# HTTP test from inside container
docker exec 73ccdc858080 curl -sS -o /dev/null -w 'HTTP %{http_code} -> %{redirect_url}\n' http://localhost/
# Result: HTTP 303 -> https://moodle.pediatriapeset.org/

# HTTP test from manager via published port
curl -sS -o /dev/null -w 'HTTP %{http_code} -> %{redirect_url}\n' http://192.168.0.105:8003/
# Result: HTTP 303 -> https://moodle.pediatriapeset.org/

# Logs showed normal login page activity, no more install loop
docker service logs moodle-rpi-stack_moodle-pediatriapeset --tail 20
```

## config.php Contents (for reference)

### Main config.php (at bind mount root, already existed)

```php
<?php  // Moodle configuration file
unset($CFG);
global $CFG;
$CFG = new stdClass();
$CFG->dbtype    = 'mariadb';
$CFG->dblibrary = 'native';
$CFG->dbhost    = 'moodle-db';
$CFG->dbname    = 'moodle_pediatriapeset';
$CFG->dbuser    = 'moodleuser';
$CFG->dbpass    = 'moodlepass123';
$CFG->prefix    = 'mdl_';
$CFG->dboptions = array (
  'dbpersist' => 0, 'dbport' => '', 'dbsocket' => '', 'dbcollation' => 'utf8mb4_unicode_ci',
);
$CFG->wwwroot   = 'https://moodle.pediatriapeset.org';
$CFG->sslproxy  = true;
$CFG->cookiesecure  = true;
$CFG->dataroot  = '/var/www/moodledata';
$CFG->admin     = 'admin';
$CFG->directorypermissions = 0777;
require_once(__DIR__ . '/lib/setup.php');
```

### public/config.php (the bootstrap loader — was missing, copied from neuro)

```php
<?php
// Moodle configuration loader.
$configfile = __DIR__ . '/../config.php';
if (!file_exists($configfile)) {
    header("Location: install.php");
    die;
}
require_once($configfile);
```

## Key Takeaways

1. **Always diff against a working sibling** when the same image is used elsewhere — it instantly reveals what's missing.
2. **`--exclude config.php` is dangerous** for Moodle copies — it catches 10+ core files, not just the app config.
3. **An empty database produces a redirect loop**, not an error message — Moodle tries to redirect to the installer.
4. **`docker service ls` showing 1/1 Running does not mean the app works** — always verify with HTTP response codes.
5. **The CLI installer (`install_database.php`) is the fastest repair path** for an empty Moodle DB — no web UI needed.