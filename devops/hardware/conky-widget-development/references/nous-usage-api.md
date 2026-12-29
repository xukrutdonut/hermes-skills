# Nous Portal usage / credits API (widget "nous")

## Auth — read the token, NEVER refresh it

Nous authenticates the CLI via OAuth device-code; Hermes persists the live state
in `~/.hermes/shared/nous_auth.json` (keys: `access_token`, `refresh_token`,
`portal_base_url`, `client_id`, `expires_at` ISO UTC, `token_type`).

**CRITICO:** NO tocar el `refresh_token` desde un script de monitorizacion. Los
refresh tokens de Nous son de un solo uso y rotan en cada canje; que un proceso
externo lo canjee sin persistir el token rotado dispara `refresh_token_reused`
y revoca TODA la cadena de sesion. Hermes lo renueva de forma transparente en
cada llamada API sobreescribiendo `nous_auth.json`: el daemon del widget solo
LEE el `access_token` fresco en cada ciclo, y si `expires_at` apunta al pasado o
tras un 401, escribe `{"stale":true, "need_relogin":true}` y conserva el ultimo
snapshot valido — nunca llama al endpoint de token.

## Endpoint

    GET {portal_base_url}/api/oauth/account
    Authorization: Bearer <access_token>
    Accept: application/json

`portal_base_url` por defecto `https://portal.nousresearch.com` (viene en el
estado). Mismo esquema que usa Hermes (`hermes_cli/nous_account.py`
`_fetch_nous_account_info`; normalizacion en `account_usage.py`
`build_nous_credits_snapshot`).

## Campos utiles de la respuesta

- `subscription`: `plan` ("Hermes Plus"), `tier`, `monthly_charge`,
  `monthly_credits`, `current_period_end` (ISO UTC), `credits_remaining`,
  `rollover_credits`. Un plan de ventana suele dar `monthly_credits:0` — el uso
  real no es un cap fijo de creditos, es una ventana. Por eso hay que mostrar
  dia/semana/mes de `usage_window`, no `credits_remaining`.
- `usage_window` — lo que dibuja el widget: `gauges[]` con entradas
  `{id: "day"|"week"|"month", label, used_bp, resets_at_ms}` donde
  `used_bp` es en **basis points (10000 = 100%)**: `pct = used_bp/10000*100`.
  Tambien: `day/week/month_resets_at_ms`, `keep_going_on_credits`,
  `auto_top_up_enabled`, `paused_reason`.
- `paid_service_access`: `allowed`, `reason` (p.ej. `no_usable_credits`),
  `member_spend_usd`, `member_spend_cap_usd` (gasto/cap por miembro).
- `user.email`, `organisation`.

## Widget (triple estandar del repo)

`fetch_nous_stats.py` (daemon 5 min, escritura atomica `/tmp/nous_stats.json`)
+ `nous_pie_gen.py` (3 donuts dia/semana/mes sobre el plan) +
`conky_nous.conf` (gap_x 3120, fila IA right-monitor: 2040 khazaddum, 2400
ollama, 2760 openrouter, 3120 nous, 3480 containers). En `start_all_conky.sh`
se registra el daemon, la entrada `[nous]` en `CONKY_INSTANCES` (da launch y
watchdog) y el restart del daemon en el bucle.

El render degrada sin romper: si el JSON tiene `need_relogin`/`stale` o esta
ausente, pinta aviso, nunca numeros falsos.