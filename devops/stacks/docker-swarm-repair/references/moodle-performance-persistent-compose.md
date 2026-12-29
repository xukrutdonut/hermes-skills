# Moodle Performance Optimization — Persistent Compose Config

Session: 2026-08-26. Optimized Moodle on rpi5 swarm (raspberrypi5-2-manager,
192.168.0.105) by making Redis cache, MariaDB tuning, and PHP OPcache/APCu
settings persistent in the swarm compose file.

## Architecture

Multiple Moodle instances (neuropediatria, pediatriapeset) share:
- One MariaDB container (separate databases per instance)
- One Redis container (separate DB numbers per instance: DB0/DB1 for
  neuropediatria sessions/cache, DB2/DB3 for pediatriapeset)
- GlusterFS bind mounts for config.php, moodledata (including muc/config.php)
- Docker external configs for PHP ini and MariaDB tuning (survive redeploy)

## Docker External Configs Pattern

Tuning files are managed as Docker swarm external configs, not inline
environment variables. This makes them version-controlled in the compose
file and immune to container recreation.

### Create the configs in the swarm

```bash
# PHP tuning (APCu + OPcache)
docker config create moodle_ini_v4 /home/arkantu/produccion/swarm-stacks/moodle.ini

# MariaDB tuning
docker config create moodle-mariadb-tuning /home/arkantu/produccion/swarm-stacks/moodle-mariadb-tuning.cnf
```

### Reference them in compose as external

```yaml
configs:
  moodle_ini_v4:
    external: true
  moodle-mariadb-tuning:
    external: true
```

### Mount into containers

```yaml
services:
  moodle-db:
    volumes:
      - type: bind
        source: /mnt/swarm-gluster/swarm-storage/mariadb-neuropediatria
        target: /var/lib/mysql
    configs:
      - source: moodle-mariadb-tuning
        target: /etc/mysql/mariadb.conf.d/99-moodle-tuning.cnf

  moodle-neuropediatria:
    configs:
      - source: moodle_ini_v4
        target: /usr/local/etc/php/conf.d/moodle.ini
```

## Redis Cache Configuration

### Redis service in compose

```yaml
  moodle-redis:
    image: redis:7-alpine
    command: redis-server --maxmemory 256mb --maxmemory-policy allkeys-lru
    deploy:
      placement:
        constraints: [node.hostname == raspberrypi5-2-manager]
      resources:
        limits:
          memory: 256M
    networks:
      - moodle-net
```

### Moodle config.php — Redis session handler

```php
$CFG->session_handler = '\core\session\redis';
$CFG->session_redis_host = 'moodle-redis';
$CFG->session_redis_port = 6379;
$CFG->session_redis_db = 0;  // neuropediatria uses DB0
// $CFG->session_redis_db = 2;  // pediatriapeset uses DB2
$CFG->session_redis_prefix = 'moodle_';
$CFG->session_redis_lock_expire = 7200;
```

### Moodle config.php — Redis application cache

Redis as a cache store must be defined in Moodle's MUC config
(`moodledata/muc/config.php`). Unlike session handler, there is NO
$CFG setting — it must be in the MUC config file.

The MUC config file lives in the moodledata bind mount (GlusterFS), so it
persists across container recreation. To add Redis as an application cache
store, edit `moodledata/muc/config.php`:

```php
// In the 'stores' array of config.php (MUC config, not main config):
'redisapp' => array(
    'name' => 'redisapp',
    'plugin' => 'redis',
    'configuration' => array(
        'server' => 'moodle-redis',
        'port' => 6379,
        'password' => '',
        'database' => 1,  // neuropediatria cache uses DB1
        // 'database' => 3,  // pediatriapeset cache uses DB3
        'prefix' => 'moodle_',
        'serialiser' => 'igbinary',
        'compressor' => 'gzip',
        'hashprefix' => '1',
    ),
    'features' => array(
        1,  // ready
        4,  // supports_multiple_identifiers
        7,  // supports_dereferencing
        8,  // supports_ttl
        9,  // supports_key_generation
        10, // supports_nesting
    ),
    'mappingsonly' => false,
    'class' => 'core_cache\redis_store',
),
```

**Pitfall**: The MUC config file must have `CLI_SCRIPT` context awareness.
When running Moodle CLI scripts (like `purge_caches.php`), the MUC config
is loaded before the CLI flag is set. If the Redis class references fail in
CLI mode, the config file may need a guard clause.

## MariaDB Tuning (moodle-mariadb-tuning.cnf)

Key settings for Raspberry Pi 5 with 8GB RAM, single Moodle instance:

```ini
[mysqld]
# InnoDB — Moodle uses InnoDB exclusively
innodb_buffer_pool_size = 512M
innodb_log_file_size    = 128M
innodb_flush_log_at_trx_commit = 2  # 1=ACID, 2=performance (crash-safe)
innodb_flush_method     = O_DIRECT
innodb_file_per_table   = 1
innodb_read_io_threads  = 4
innodb_write_io_threads = 4

# Connections
max_connections         = 100
thread_cache_size       = 16
table_open_cache        = 4000
table_definition_cache  = 800

# Query cache OFF (Moodle 4+ does not use it)
query_cache_type        = 0
query_cache_size        = 0

# Temp tables
tmp_table_size          = 64M
max_heap_table_size     = 64M

# Buffers (per-thread)
sort_buffer_size        = 4M
join_buffer_size        = 4M
read_buffer_size        = 2M
read_rnd_buffer_size   = 2M

# No replication needed
skip_log_bin
```

## PHP Tuning (moodle.ini)

```ini
; OPcache
opcache.enable = 1
opcache.enable_cli = 1
opcache.memory_consumption = 384
opcache.max_accelerated_files = 20000
opcache.revalidate_freq = 60
opcache.use_stale_while_validate = 1
opcache.validate_timestamps = 1

; APCu (for Moodle local cache)
apc.enabled = 1
apc.enable_cli = 1
apc.shm_size = 64M
```

## Redis DB Allocation Pattern

When multiple Moodle instances share one Redis container, allocate DB
numbers carefully to avoid collisions:

| Instance       | Sessions DB | Cache DB |
|----------------|-------------|----------|
| neuropediatria | 0           | 1        |
| pediatriapeset | 2           | 3        |
| (future)       | 4           | 5        |

Each Moodle instance's config.php sets `session_redis_db` and the MUC
config sets `database` for the cache store. Never share a DB number
between instances — session data and cache must be isolated.

## Making Changes Persistent

1. Edit compose file: `/home/arkantu/produccion/swarm-stacks/moodle-rpi-stack.yml`
2. Create/update Docker configs: `docker config create <name> <file>`
3. If a config already exists, remove and recreate:
   ```bash
   docker config rm moodle_ini_v4
   docker config create moodle_ini_v4 /path/to/moodle.ini
   ```
4. Deploy: `docker stack deploy -c moodle-rpi-stack.yml moodle-rpi-stack`
5. Bind-mounted files (config.php, muc/config.php) update automatically —
   no redeploy needed for those. Docker configs require redeploy.
6. Commit to the swarm-stacks repo for version control.

## Verification

```bash
# Check Redis is being used for sessions
ssh arkantu@192.168.0.105 "
  docker exec \$(docker ps -q -f name=moodle-redis) redis-cli INFO keyspace
"

# TTFB measurement (warm cache)
ssh arkantu@192.168.0.105 "
  docker exec \$(docker ps -q -f name=moodle-neuropediatria) \
    curl -sS -o /dev/null -w 'TTFB: %{time_starttransfer}s\n' http://localhost/
"

# MariaDB buffer pool loaded
ssh arkantu@192.168.0.105 "
  docker exec \$(docker ps -q -f name=moodle-db) \
    mysql -u root -p<pass> -e \"SHOW VARIABLES LIKE 'innodb_buffer_pool_size';\"
"
```

## Results

- TTFB neuropediatria (warm): ~90ms (down from ~300ms+)
- TTFB pediatriapeset (warm): ~190ms
- Load average on rpi5: 0.80
- All 4 services with full replicas: moodle-db 1/1, moodle-redis 1/1,
  moodle-neuropediatria 2/2, moodle-pediatriapeset 1/1

## Pitfalls

- **MUC config vs main config.php**: Redis sessions are set in the main
  `config.php` via `$CFG->session_*`. Redis cache stores are set in
  `moodledata/muc/config.php` — a completely different file. There is no
  `$CFG` key for MUC cache store definitions.
- **Docker config update requires removal**: `docker config create` fails
  if the config already exists. Must `docker config rm` first, then recreate.
  The compose references the config by name, so it picks up the new version
  on `docker stack deploy`.
- **Redis maxmemory must match container limit**: If Redis container memory
  limit is 256M and `--maxmemory 256mb`, Redis will evict keys exactly at the
  container limit, which is correct. If maxmemory > container limit, the
  OOM killer kills Redis. If maxmemory < container limit, Redis wastes RAM.
- **Multiple instances on one Redis**: Use different DB numbers (0,1,2,3...)
  per instance. Never share a DB number — sessions and cache must be isolated.