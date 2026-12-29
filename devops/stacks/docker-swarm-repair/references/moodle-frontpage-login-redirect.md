# Moodle Frontpage Login Redirect — enablemyhome Config Fix

## Context

- **Host**: 192.168.0.105 (raspberrypi5-2-manager, swarm leader)
- **Broken service**: `moodle-rpi-stack_moodle-pediatriapeset` (port 8003)
- **Working sibling**: `moodle-rpi-stack_moodle-neuropediatria` (port 8002)
- **DB**: `moodle-db` (MariaDB 10.11), databases `moodle_pediatriapeset` (broken) and `moodle` (working)

## Symptoms

After the initial repair (missing config.php files + empty database), Moodle was functional but redirected all anonymous visitors from `https://moodle.pediatriapeset.org/` to `/login/index.php` instead of showing the frontpage with the course list.

The HTTP flow was:
```
GET / → HTTP 303 → https://moodle.pediatriapeset.org/ → HTTP 303 → /login/index.php
```

The working sibling (neuropediatria) served the frontpage directly:
```
GET / → HTTP 200 (title: "Página Principal | MNP")
```

## Root Cause

The `enablemyhome` setting in `mdl_config` was set to `0` in the pediatriapeset database. Moodle's `index.php` (the frontpage) contains this code:

```php
if (empty($CFG->enablemyhome)) {
    if (!isloggedin()) {
        // Non-logged-in users must log in first (forcelogin may be off, but the
        // page they are headed for is disabled, so send them to the login page).
        redirect(get_login_url());
    }
}
```

When `enablemyhome` is empty or `0`, Moodle redirects ALL unauthenticated visitors to the login page, regardless of `forcelogin` being `0`. This is intentional behavior — the comment says "the page they are headed for is disabled" — but it's surprising because `forcelogin=0` is supposed to allow guest access.

The working sibling had `enablemyhome=1`, so the `if (empty($CFG->enablemyhome))` branch was skipped, and the frontpage was served to anonymous visitors.

## Diagnosis Steps

1. **Compared HTTP behavior**: Both services returned HTTP 303 on `/` (redirect to https domain), but after following redirects, neuropediatria served the frontpage (HTTP 200, title "Página Principal") while pediatriapeset redirected to `/login/index.php` (HTTP 200, title "Entrar al sitio").

2. **Compared config tables via SQL**: Ran a cross-database JOIN to find settings where values differ:
   ```sql
   SELECT n.name, n.value AS neuro_val, p.value AS pedia_val
   FROM moodle.mdl_config n
   JOIN moodle_pediatriapeset.mdl_config p ON n.name = p.name
   WHERE n.value != p.value ORDER BY n.name;
   ```
   Also found settings missing from pediatriapeset:
   ```sql
   SELECT name, value FROM moodle.mdl_config
   WHERE name NOT IN (SELECT name FROM moodle_pediatriapeset.mdl_config);
   ```

3. **Identified the culprit**: `enablemyhome` was `0` in pediatriapeset and `1` in neuropediatria. Also `guestloginbutton` was `0` vs `1`, and `allowguestaccess` didn't exist in pediatriapeset.

4. **Read the source code**: Confirmed the logic in `/var/www/html/public/index.php` — the `empty($CFG->enablemyhome)` check redirects unauthenticated users to login.

## Repair Procedure

### Step 1: Fix the config in the database

```bash
DB=$(ssh arkantu@192.168.0.105 "docker ps --filter name=moodle-db --format '{{.ID}}'")

# Fix enablemyhome
ssh arkantu@192.168.0.105 "docker exec $DB mysql -u moodleuser -pmoodlepass123 moodle_pediatriapeset -e \"UPDATE mdl_config SET value='1' WHERE name='enablemyhome';\""

# Fix guestloginbutton
ssh arkantu@192.168.0.105 "docker exec $DB mysql -u moodleuser -pmoodlepass123 moodle_pediatriapeset -e \"UPDATE mdl_config SET value='1' WHERE name='guestloginbutton';\""

# Add allowguestaccess (didn't exist)
ssh arkantu@192.168.0.105 "docker exec $DB mysql -u moodleuser -pmoodlepass123 moodle_pediatriapeset -e \"INSERT INTO mdl_config (name, value) VALUES ('allowguestaccess', '1') ON DUPLICATE KEY UPDATE value='1';\""
```

### Step 2: Purge Moodle caches

```bash
ssh arkantu@192.168.0.105 "docker exec 73ccdc858080 php -r 'define(\"CLI_SCRIPT\", true); require_once(\"/var/www/html/public/config.php\"); purge_all_caches(); echo \"Cache purged\n\";'"
```

### Step 3: Verify

```bash
# Test from inside the container with reverse-proxy headers
docker exec 73ccdc858080 bash -c 'curl -sS -L -o /dev/null -w "HTTP %{http_code} | URL: %{url_effective} | redirects: %{num_redirects}\n" -H "X-Forwarded-Proto: https" -H "Host: moodle.pediatriapeset.org" http://localhost/'
# Result: HTTP 200 | URL: http://localhost/ | redirects: 0

# Check the page title
docker exec 73ccdc858080 bash -c 'curl -sS -H "X-Forwarded-Proto: https" -H "Host: moodle.pediatriapeset.org" http://localhost/ | grep -i "<title>"'
# Result: <title>Página Principal | PediatriaPeset</title>

# Test via external port
curl -sS -L -o /dev/null -w 'HTTP %{http_code} | URL: %{url_effective} | redirects: %{num_redirects}\n' -H 'X-Forwarded-Proto: https' http://192.168.0.105:8003/
# Result: HTTP 200 | URL: https://moodle.pediatriapeset.org/ | redirects: 1
```

## Key Takeaways

1. **`enablemyhome` controls frontpage access for anonymous users**: When disabled (0/empty), Moodle redirects unauthenticated visitors to login even if `forcelogin=0`. This is by design but counterintuitive.
2. **DB config diff is the fastest diagnosis path**: Comparing `mdl_config` between a working and broken instance via cross-database SQL JOIN instantly isolates the misconfigured setting — no need to read PHP source code first.
3. **Always purge caches after SQL config changes**: Moodle caches config in MUC (Moodle Universal Cache). After changing `mdl_config` directly via SQL, run `purge_all_caches()` via CLI, or the app will keep using the stale cached value.
4. **Use `X-Forwarded-Proto: https` when testing behind a reverse proxy**: Without this header, Moodle with `$CFG->sslproxy=true` may not behave the same as in production.
5. **The "DB config diff" pattern generalizes**: Any time two instances of the same app (Moodle, WordPress, etc.) behave differently with the same code, diff their config tables. The technique works for any app that stores config in a database table.