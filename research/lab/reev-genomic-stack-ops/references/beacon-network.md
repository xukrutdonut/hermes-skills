# GA4GH Beacon Network federation (SeqvarBeaconNetworkCard)

The card `components/SeqvarBeaconNetworkCard/SeqvarBeaconNetworkCard.vue` answers "is this variant observed in other centres' data" by POSTing a Beacon v2 boolean query and showing per-beacon HIT/MISS/NO_ASSEMBLY/ERROR.

## Why it is a direct query, not an iframe

The old widget embedded `beacon-network.org/#/widget?...` in an iframe. That portal (the GA4GH federation aggregator) is unreachable from this network (resolves to 35.239.206.11 but the TLS/port connect times out), so the button silently did nothing. The fix (2026): query the individual member beacons directly and aggregate. Do not reintroduce an iframe dependency on a single aggregator.

## Query contract (Beacon v2 boolean)

- Standard endpoint: `POST <base>/gbeacons`. Response carries `responseSummary.exists` (bool) and an optional `error.errorMessage`.
- Variant fields: `referenceName`, `start`, `end` (0/1-based per impl), `referenceBases`, `alternateBases`, `assemblyId` (GRCh37/GRCh38), `requestedGranularity: "boolean"`, optional `datasetIds`.
- Parse: an `error.errorMessage` matching `/no data for assembly/i` means the beacon holds a DIFFERENT build => surface NO_ASSEMBLY (a statement about the beacon's data, not about the variant). Otherwise `responseSummary.exists` => HIT/MISS.
- Query every beacon independently (Promise.allSettled) with a per-beacon AbortController timeout (~15 s) so one down beacon returns ERROR, not a dead card.

## Reachable public beacon (verified from the desktop)

- `https://beacon.afrigen-d.org` — dataset `public` = "H3A V6 African Reference Panel". CORS `Access-Control-Allow-Origin: *`, so the browser fetch works from the REEV SPA.
  - Custom endpoint `/api/g_variants` (NOT `/gbeacons` or `/beacon/v2/gbeacons` — those are 404).
  - The body must NOT carry a `meta` object; the beacon rejects it with 400 ("This beacon does not support the parameter(s): meta"). Send only the field list above.
  - GRCh38 ONLY: a GRCh37 query returns 501 "This beacon holds no data for assembly GRCh37".
  - Probe: `curl -X POST https://beacon.afrigen-d.org/api/g_variants -H 'Content-Type: application/json' -d '{"referenceName":"17","start":43071095,"end":43071095,"referenceBases":"G","alternateBases":"T","assemblyId":"GRCh38","requestedGranularity":"boolean"}'` → `{"responseSummary":{"exists":false}}`.

## Dead / not reachable from this network

- `beacon-network.org` (aggregator) — connect timeout.
- `gbeacons.ega-archive.org` (EGA) — 403 Access forbidden.
- Ensembl liftover (`rest.ensembl.org/assembly/map/human/GRCh37/GRCh38/...`) — 404 even on its own doc example, so no server-side GRCh37→GRCh38 lift; GRCh37 variants therefore answer NO_ASSEMBLY against GRCh38-only beacons.

## Extending coverage

- The registry is `BEACON_REGISTRY` in `src/ext/reev-frontend-lib/src/lib/beacon.ts` (lib is aliased by the app via vite/tsconfig `@bihealth/reev-frontend-lib` → `src/ext/reev-frontend-lib/src`, so edits apply without publishing the package). Add `{id, label, url, endpoint, assemblies}` entries; each is queried independently. Confirm reachability AND CORS from this network before adding.
- lifecycle: the lib is a nested git repo (NeuropediaLAB/reev-frontend-lib). Commit+push inside the lib first on a feature branch; only then bump the gitlink in reev-src.
