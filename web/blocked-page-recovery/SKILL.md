---
name: blocked-page-recovery
description: "Use when a fetch fails: 403/429, paywall, WAF, bot wall."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Research, Archives, Wayback, Paywall, WAF, Fallback]
    related_skills: [grounded-citations]
---

# Blocked-Page Recovery

When a page won't fetch — 403/429, Cloudflare "Just a moment...", a paywall,
or a bot-detection interstitial — don't give up and don't loop on the same
URL. Third-party services often hold a **copy** of the page. Work down this
ladder, cheapest first.

## The ladder

```
1. Wayback Machine  — archive.org "available" API  (snapshot + timestamp)
2. archive.today    — domain rotation: archive.ph → .md → .li → .is
3. Jina Reader      — only if JINA_API_KEY is set  (live server-side render)
4. API-first pivot  — look for /api/, /graphql, .json, or RSS on the same host
5. Self-hosted search engine — a local SearXNG (JSON API) when the public
   engines all serve captchas
6. Real browser     — browser tool as the last, most expensive resort
```

Run it in one shot with the bundled script:

```bash
python3 scripts/recover_page.py "https://example.com/blocked-article" --json
```

The script tries each route in order, validates every body (see "Fake
successes" below), and prints the first genuine hit with its provenance.

## Provenance discipline (non-negotiable)

Every recovered copy carries a provenance you MUST preserve when citing:

| Route | Provenance | How to cite |
|-------|-----------|-------------|
| Wayback / archive.today | `snapshot` | Cite WITH the snapshot date: "as archived 2026-08-06". Never present a snapshot as the live page — it may be stale. |
| Jina Reader | `live` | Server-side re-render of the live page; cite normally. |
| Live fetch / browser | `live` | Cite normally. |

If the user needs *current* data (prices, availability, breaking news), a
snapshot is context, not an answer — say so explicitly and note its age.

## Manual routes

### 1. Wayback Machine (best provenance, try first)

```bash
# Discovery: returns closest snapshot URL + timestamp as JSON
curl -sL "https://archive.org/wayback/available?url={URL}"
# Then fetch archived_snapshots.closest.url
```

For enumerating many snapshots (or recovering deleted pages), the CDX index:

```bash
curl -sL "https://web.archive.org/cdx/search/cdx?url={URL}&output=json&limit=10"
```

CDX intermittently returns 503 under load — if it does, fall back to the
`available` API; don't retry-hammer it.

Works for: any publicly crawled URL. Fails for: robots-blocked sites,
never-crawled URLs, JS-only SPAs (snapshots don't render).

### 2. archive.today (paywalls, deleted content)

User-submitted archives — often has paywalled news articles Wayback lacks.
Rate-limits aggressively (429) and rotates domains, so iterate:

```bash
for d in archive.ph archive.md archive.li archive.is; do
  curl -sL --max-time 20 "https://$d/newest/{URL}" -o ~/.hermes/cache/scratch/page.html \
    -w "%{http_code}" && break
done
```

**Validate the body, not the status code** — a 429 still ships several KB of
rate-limit HTML that looks like a success to a size check alone.

### 3. Jina Reader (requires JINA_API_KEY)

`r.jina.ai` re-renders the live page in a real browser server-side and
returns markdown. Anonymous access is dead (401 → Turnstile); a key is
required:

```bash
curl -s -H "Authorization: Bearer $JINA_API_KEY" "https://r.jina.ai/{URL}"
```

Handles JS SPAs that archives can't. Skip this route entirely when the env
var is unset.

### 4. API-first pivot

WAFs protect the HTML surface far more aggressively than the data endpoints
behind it. After 2-3 blocked attempts on a site, stop fighting the HTML and
look for:

- `/api/...`, `/graphql`, or `.json` variants of the page URL
- An RSS/Atom feed (`/feed`, `/rss`, `<link rel="alternate">` in any copy
  you did recover)
- A sitemap (`/sitemap.xml`) revealing canonical URLs that may not be gated

**Reddit specifically**: reddit.com and old.reddit return 403 to curl and
the automation browser; `reddit.com/.json` gets a login wall; mirrors
(redlib/libreddit instances) sit behind Anubis/Cloudflare; r.jina.ai
forwards the 403. The working read-only path is the Arctic-Shift archive
API (no auth):

```bash
# post body (accepts bare or t3_ ids)
curl -s "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=<id>"
# comments (up to 100 per page)
curl -s "https://arctic-shift.photon-reddit.com/api/comments/search?link_id=<id>&limit=100"
```

Read the comments, not just the post: authors routinely publish honest
corrections or non-gamed metrics as top comments that the post body omits.

### 5. Self-hosted search engine (when every public engine blocks)

Google, Bing, DuckDuckGo and Brave increasingly answer automated clients with
captchas or "unusual traffic" walls; Bing silently degrades a quoted query to
unrelated results. When that happens, stop rotating public engines and use a
**local SearXNG** (the homelab runs one as a container; find the host port with
`docker ps --format '{{.Names}} {{.Ports}}' | grep -i searx`). Its JSON API
needs no key and aggregates the engines server-side, so the captcha is thrown
where the instance runs, not at you:

```bash
curl -s -m 15 "http://127.0.0.1:<port>/search?q=<urlencoded>&format=json" \
  | python3 -c "import sys,json; [print('•',r['title'],'\n ',r.get('url',''),'\n ',r.get('content','')[:200]) for r in json.load(sys.stdin).get('results',[])]"
```

Search engines block on the *client*, not the query — one local instance serves
any number of searches. If none is reachable, fall through to the API-first
pivot or the browser.

## Artículos académicos (PMC / editoriales)

Cuando el ZIP de material suplementario de PMC devuelve un HTML «Preparing to download…»
(challenge de Cloudflare) y la web de la editorial da 403, no insistas con UA/cookies. El
texto completo y las **tablas** están en el XML de Europe PMC:

```sh
curl -sL "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC<id>/fullTextXML" -o art.xml
```

- Parsea `<table-wrap>` → `<tr>` → `<td>/<th>`: las tablas numéricas salen enteras aunque el
extractor web de la página solo devuelva el abstract.
- El endpoint `.../supplementaryFiles` de Europe PMC puede responder 500 (HTML de error);
no es un fallo de red, busca los datos en el XML.
- Si las cabeceras jerárquicas de una tabla quedan ambiguas en el XML (colspan perdido),
descarga la página del artículo en PMC con `curl -A "Mozilla/5.0 ... Chrome/126 Safari/537.36"`
(el HTML de PMC suele servir sin challenge) y mapea columnas contra él antes de fijar
índices en el parser: no adivines si un número es profundidad o Fold-80.
- `search?query=PMCID:PMC<id>&format=json&resultType=core` da `hasSuppl` y las accesiones
del artículo.

## Fake successes — routes that LIE

These return HTTP 200 with a plausible body that is NOT the page. The script
rejects them automatically; reject them manually too:

- **Google Cache is dead** (since mid-2024). `webcache.googleusercontent.com`
  returns 200 + tens of KB, but it's a Google Search interstitial with a JS
  redirect, not a cache. Never use it.
- **AMP caches** (`*.cdn.ampproject.org`) mostly return a ~300-byte
  `<title>Redirecting</title>` meta-refresh stub pointing back at the
  original (blocked) URL. Treating that as success creates a fetch loop.
- **Rate-limit bodies**: archive.today 429 pages are multi-KB HTML. Check for
  the target's actual content (title words, expected strings), not just size.

Detection heuristics the script applies: body under a per-route byte floor;
meta-refresh/JS-redirect stubs whose target is the original host; interstitial
titles ("Just a moment", "Redirecting", "Google Search", "Attention Required").

## Proxy relays: don't

Generic "web proxy" relays are man-in-the-middle by construction. Never send
cookies or Authorization headers through one, and don't use them for anything
the user will rely on — provenance is unverifiable. Prefer archives, which at
least timestamp their copies.
