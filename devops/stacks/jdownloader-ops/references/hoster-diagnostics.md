# XFSS hoster diagnostics (uploadcloud.pro, hot4share)

Both are XFileSharingPro-script sites handled by JDownloader's generic XFileSharingProBasic wrapper.

## Reading the JD side

- Per-hoster log: `logs/<epoch>/<hoster>_jd.plugins.hoster.<Plugin>.log.0`. Shows `handlePremium`/`handleFree`, which form the plugin searched for, and the account properties (ACCOUNT_TYPE, cookies with xfss value, apikey).
- Skip reasons: `DownloadWatchDog.log.0` → `setFinalLinkStatus` lines. `Account:null` in the candidate means no account was attached to that host at that moment (e.g. account was removed or not set for that link).

## uploadcloud.pro

- Daily premium cap: 15,360 MB/day. When exhausted the link page (even logged in) omits the premium download form and shows `Download traffic limit reached: 15360 Mb per day`; the plugin then fails with ERROR_PLUGIN_DEFECT.
- Traffic return policy (site states it): no single daily reset; traffic returns in portions, 24 h after each download. ETA via `/account/?get_eta=1&token=<apikey>` (apikey is in the account properties) → response is a 302 whose `set-cookie: msg=` carries the URL-encoded answer.
- Account status/expire date: GET `/account/` with fresh cookies; expire date is an `<input ... value="DD Month YYYY">` in the Premium block. Renewing premium extends the date but does NOT credit traffic.
- Second, unrelated failure mode now seen on this site: the account check itself is blocked by **Anubis (Techaro) proof-of-work**. The `accountCheck_*.log.0` shows the page body `Anubis by Techaro (techaro.lol)` and a stack of `Browser.checkForBlockedByAfterLoadConnection` ← `antiDDoSForHost.sendRequest` ← `XFileSharingProBasic.loginWebsite`. This is not a traffic issue and not a plugin defect: the website login can never complete while the wall is up, so the account is dead for JD regardless of the plan. Verify with a plain curl of `/?op=my_account` from .105; if the HTML is an Anubis challenge page, report it as an account-level dead end (browser-fresh cookie import or wait for the hoster) and offer to remove that hoster's links from the queue.

## hot4share

- Free accounts have a small daily traffic quota; per-attempt minimum ~240 MB. When exhausted, JD marks the links `CONDITIONAL_SKIPPED|WaitForAccountTrafficSkipReason` and simply does not start them (no error shown in UI).
- Read the account type from the JD properties (`ACCOUNT_TYPE=FREE|PREMIUM`) and confirm it on the userpanel: `?op=my_account` renders `... / <used> of <total> / Traffic available today / <N> Mb / Free account` when the plan has lapsed. The account silently falling back to FREE is the usual reason a queue that used to download stops dead.
- **Do not trust "Traffic available today" as remaining traffic.** On a free account it sits at its nominal full value (e.g. 10000 Mb) while the same site still refuses a 240 MB file. Quote the panel figure and JD's parsed `WaitForAccountTrafficSkipReason(<N> MiB required)` together; the skip reason is what governs whether a download starts.
- Fix paths: wait for the site's daily reset and re-check the links; buy premium on that hoster (separate from any other hoster's premium); or remove the account and fall back to anonymous free mode (slower, may hit captchas).

## Curl recipe (run from .105, same IP as JD)

```sh
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
# fresh session:
curl -c jar.txt -A "$UA" --data-urlencode op=login --data-urlencode 'login=<email>' \
     --data-urlencode 'password=<pw>' -o /dev/null 'https://<host>/'
# link page with existing cookies:
curl -b 'xfss=<value>; login=<email-urlenc>; lang=english' -A "$UA" '<link>.html'
```

Extract xfss/login values and apikey from the JD per-hoster log's COOKIE_STORAGE block. Diagnose by grepping the page for `traffic limit`, `method_premium`, `File not found`, and by listing `<form>` tags (the XFSS premium flow expects a download1 → download2 form sequence; its absence plus a quota message = traffic exhausted, not a plugin bug).
