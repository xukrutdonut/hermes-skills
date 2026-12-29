# Guacamole Connection Parameter Management via PostgreSQL

Guacamole (bundled image like `flcontainers/guacamole` or custom
`127.0.0.1:5555/guacamole:glusterfs-fix`) stores all SSH/VNC/RDP
connection parameters in a PostgreSQL database inside the container.
When connections fail (wrong port, wrong host, bad credentials), the
fix is a SQL UPDATE — not a config file edit.

## Schema

```
guacamole_connection
  connection_id    SERIAL PRIMARY KEY
  connection_name  TEXT  (e.g. 'rpi3b-3')

guacamole_connection_parameter
  connection_id    FK -> guacamole_connection
  parameter_name   TEXT  ('hostname', 'port', 'username', 'password')
  parameter_value   TEXT
```

There is NO `hostname` or `port` column on `guacamole_connection`
itself — all connection parameters are key-value rows in
`guacamole_connection_parameter`.

## Accessing the Database

```bash
# Get the guacamole container ID
CID=$(ssh arkantu@<node> "docker ps --filter name=guacamole --format '{{.ID}}' | head -1")

# List all connections
ssh arkantu@<node> "docker exec \$CID psql -U guacamole -d guacamole_db -c \
  \"SELECT connection_id, connection_name FROM guacamole_connection;\""

# List all parameters for specific connections
ssh arkantu@<node> "docker exec \$CID psql -U guacamole -d guacamole_db -c \
  \"SELECT c.connection_name, p.parameter_name, p.parameter_value \
   FROM guacamole_connection c \
   JOIN guacamole_connection_parameter p ON c.connection_id = p.connection_id \
   WHERE c.connection_name IN ('rpi3b-3','rpi3b-4') \
   ORDER BY c.connection_name, p.parameter_name;\""
```

## Fixing Wrong Port / Hostname

Observed: rpi3b-3 had port=20, rpi3b-4 had port=19 (should be 22 for
both). These were corrupted/wrong values in the DB, not config file
issues.

```bash
ssh arkantu@<node> "CID=\$(docker ps --filter name=guacamole --format '{{.ID}}' | head -1)

# Fix port for a connection
docker exec \$CID psql -U guacamole -d guacamole_db -c \
  \"UPDATE guacamole_connection_parameter SET parameter_value = '22' \
   WHERE connection_id = (SELECT connection_id FROM guacamole_connection \
     WHERE connection_name = 'rpi3b-3') AND parameter_name = 'port';\"
"
```

## Restarting Guacamole After DB Changes

Guacamole reads connection params from the DB on each connection
attempt, so a restart is not strictly required for parameter changes.
However, `docker service update --force` can be used to force a
container restart if needed:

```bash
# This can take 60-90s on ARM SBCs — the service goes to 0/1 during update
ssh arkantu@<node> "docker service update --force security-stack-rpi3b_guacamole"
```

**Pitfall**: `docker service update --force` may appear to hang (repeated
"overall progress: 0 out of 1 tasks" for 30+ seconds). This is normal on
RPi3B — the image pull / container creation is slow. Wait for the
health check to pass (`Up X minutes (healthy)`) before declaring
success.

**Pitfall**: `docker service restart` does NOT exist as a Docker command.
Use `docker service update --force` instead.

## Verifying SSH Reachability from Guacamole

Before blaming Guacamole, verify the guacd container can actually
reach the target host's SSH port:

```bash
ssh arkantu@<node> "CID=\$(docker ps --filter name=guacamole --format '{{.ID}}' | head -1)
docker exec \$CID timeout 5 bash -c 'echo | nc -w3 <target-ip> 22' 2>&1"
```

A successful SSH connection returns the SSH banner
(`SSH-2.0-dropbear_...` on DietPi). If nc returns nothing or times out,
the target host is down or firewalling — not a Guacamole config issue.

## Environment (security-stack-rpi3b)

- Stack: `security-stack-rpi3b` on the rpi3b swarm (rpi3b-4 is Leader)
- Service: `security-stack-rpi3b_guacamole` (replicated 1/1)
- Image: `127.0.0.1:5555/guacamole:glusterfs-fix`
- Published ports: 4822 (guacd), 8083 (web UI)
- DB: PostgreSQL inside the same container (not a separate service)
  - User: `guacamole`, DB: `guacamole_db`
  - GUACAMOLE_HOME=/config/guacamole
- guacd uses Dropbear SSH on DietPi nodes (not OpenSSH)
- Swarm nodes: rpi3b-1 (.101), rpi3b-3 (.103), rpi3b-4 (.104 Leader)
  — rpi3b-2 (.102) is NOT in the swarm (physically down)