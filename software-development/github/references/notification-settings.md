# GitHub email notifications (settings → notifications)

Notification preferences are **web-UI only**: neither `gh` nor the REST API exposes an
endpoint for them (`gh auth status` works and identifies the account, but the token
doesn't carry these prefs). Plan on driving the web page.

## Where to drive it

- `desktop_preview(action="open", url="https://github.com/settings/notifications")` opens
the logged-in session (the preview pane is already authenticated as the user; no vault
entry or credentials needed). Read with `desktop_preview(action="read")`, then
`drive_preview(action="elements")` and act by ref.
- Before trusting any `js()`/`page_info()` text from `browser_exec(local=true)`, print
`location.href` and confirm it is the page you navigated to — the local browser keeps
several tabs open and the eval can land on a different one. If it is not the target,
use the preview pane instead of retrying navigation.

## Page map (Settings → Notifications)

**Subscriptions**
- *Watching* — repos/teams/conversations you watch. This is the bulk-email source
  (repo activity). Off-switch = Email channel off.
- *Participating, @mentions and custom* — mentions, replies, subscribed events. Keep the
  Email channel here unless the user explicitly wants mentions silenced too.
- *Customize email updates* — extra events when participating or watching.
- *Ignored repositories* — never notified.

**System**
- *Actions* — failed-workflow only by default.
- *Dependabot alerts* (CLI/GitHub) and *Dependabot email digest* ("Don't send").
- *Security campaign emails* (Off by default).
- *Agent sessions* — also ships with Email on.
- *Deploy key alert email*, *In-product messages* (marketing) — Off by default.

## Changing a channel

1. Click the `Notify me: on GitHub, Email` button (one per section; the refs distinguish
   them — e.g. first one = Watching, second = Participating).
2. The dialog `Select notification channels` shows option rows **On GitHub** and
   **Email**. Clicking a row **toggles** it: to stop emails, click the **Email** row to
   deselect it (do not click On GitHub). Then **Save**.
3. Verify: the button label collapses to `Notify me: on GitHub`. Reload the page and
   read again to confirm the change persisted server-side.

Report the remaining email-enabled channels that were left on and why (mentions vs bulk),
and offer to turn them off — don't silently disable mention emails.

## Other ways emails arrive

- Per-repo *Watch* on few specific repos: `View watched repositories` → Unwatch, or
  Ignore the repo.
- Per-thread: the `unsubscribe` footer link in the email itself.
- Custom routing / default email: under *Default notifications email*.
