# Apache Guacamole 1.6.0 — Auth Backend & Login Lockout

Topical depth for the Guacamole service in the homelab security stack (Swarm on the `.101` cluster,
stack file `/home/arkantu/produccion/security-stack-rpi3b.yml`, host port `8084` -> container `8080`,
config volume on gluster at `.../security-stack/guacamole` mounted at `/config`, `GUACAMOLE_HOME=/config/guacamole`).

## Symptom: "it does not accept my username and password"

The most common cause is NOT a bad or lost password. Guacamole keeps an **in-memory**
authentication-failure tracker: after a handful of failed attempts from one client IP it blocks
that IP outright and logs a `Blocking authentication attempt` line. Once blocked, **correct**
credentials fail too, and the user typically re-tries, refilling the counter.

Because the counter and the block list live only in memory, the fix is a container restart — not
waiting, not re-entering credentials, not a host reboot:

    docker service update --force security-stack-rpi3b_guacamole

DB, users and connections are volume-backed and survive this untouched.

## Do NOT treat `guacadmin` in the logs as "my config was not saved"

The tracker logs the **username the client attempted**, which can come from a stale browser autofill,
another device, or a leftover tab — not the account actually stored in the database. Before assuming
config loss, a reboot, or a missing volume, **query the DB and confirm the real account exists**.
Then say plainly that config is persistent and why, instead of asking the user to wait and retry.

## Verifying the account in PostgreSQL

The stack also runs `security-stack-rpi3b_guac-postgres` (postgres:13). Inspect it with:

    docker exec -i <guac-postgres-container> psql -U guacamole -d guacamole_db -c '\dt'

Guacamole's JDBC auth backend splits a user across two tables:

- `guacamole_entity` -> `entity_id`, `name`, `type` (`USER` / `USER_GROUP`)
- `guacamole_user`  -> `user_id`, `entity_id`, `password_hash`, `password_salt`, `password_date`,
  `disabled`, `expired`, `valid_from`, `valid_until`, ...

**There is no `username` column on `guacamole_user`** — querying it errors out. Join to the entity table:

    SELECT e.name AS username, u.password_hash, u.password_salt, u.password_date, u.disabled, u.expired
    FROM guacamole_user u
    JOIN guacamole_entity e ON u.entity_id = e.entity_id
    WHERE e.type = 'USER';

If the row is present, `disabled`/`expired` are false, and `password_date` is old, the credentials are
fine and the problem is the in-memory block above.

## Practical pitfalls

- The Guacamole image in this stack is the private ARM64 build pushed to the local registry, not the
  upstream multi-arch tag; do not swap images to "fix" auth.
- Do not restart the postgres service to clear a login problem — the tracker is in the guacamole
  container, and bouncing the DB needlessly loses other clients' sessions.
