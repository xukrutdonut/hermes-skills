# OpenRouter usage / consumption API

Base: `https://openrouter.ai/api/v1`. Auth: `Authorization: Bearer <key>`
(and `HTTP-Referer` / `X-Title` optional).

## Two kinds of key

- **Standard/provisioning key** (`OPENROUTER_API_KEY`, starts `sk-or-v1-…`):
  works for `/key` and `/credits`. Does NOT expose per-account activity.
- **Management key**: required for the analytics endpoints. Without it,
  `GET /activity` and `GET /analytics/meta` return
  `403 {"error":{"message":"Only management keys can fetch activity for an account"}}`.
  You create it in the dashboard (Settings → keys/provisioning); the user
  authorised this and it is stored in `~/.hermes/.env` as
  `OPENROUTER_MGMT_KEY`. Never print its value.

## Endpoints used by the conky widget

- `GET /key` → `data`: `usage_daily`, `usage_weekly`, `usage_monthly` (USD $),
  `limit`, `limit_remaining`, `free_model_daily_requests`. Key-scoped spend.
- `GET /credits` → `data`: `total_credits`, `total_usage` (account balance).
- `POST /analytics/query` (management key) → exact REQUEST COUNTS. This is the
  only place the "this week's requests" number comes from; it is NOT in the
  public API. Body shape (granularity day/week/month; dimensions/metrics
  discovered from `GET /analytics/meta`):

    {"granularity":"day",
     "start":"YYYY-MM-DD","end":"YYYY-MM-DD",
     "group_by":["model"]}          # optional, for a per-model breakdown

  Response rows carry `requests` and `usage` (USD) per bucket/model.
  Query the last 7 days with `granularity:"day"` and sum for the week; use
  `granularity:"week"`/`"month"` for the coarser totals.

## USD → EUR

Provider bills in USD; the user wants everything in EUR. Free, no-key ECB
rates: `GET https://api.frankfurter.app/latest?from=USD&to=EUR` →
`{"rates":{"EUR":0.89…}}`. Cache the rate in-process for ~1h and persist it in
the stats JSON; if the FX fetch fails, reuse the last known rate from the
previous JSON rather than showing a wrong/1.0 value.

## Field names emitted by the widget fetcher (JSON contract)

`usage_daily/weekly/monthly`, `limit`, `limit_remaining`, `balance`,
`total_credits`, `requests_today/week/month`, `usage_week`, `free_used`,
`free_limit`, `by_model_week[]`, `eur_rate`, `eur_daily/week/month/limit/
balance/credits`, plus `error_analytics` when the mgmt query fails.
