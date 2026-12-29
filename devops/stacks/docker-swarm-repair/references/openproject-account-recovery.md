# OpenProject account recovery in Docker Swarm

Use this workflow when an OpenProject user cannot sign in and the instance is deployed as a Swarm service.

1. Locate the live application, not just the node that manages the stack. Inspect the service's current task placement/container and verify the reverse proxy's upstream reaches that instance. A manager node and the node running the application task may differ.
2. Inspect the target account's active/locked state and failed-login counter in the live application. Read the password policy from that same running version/configuration; do not infer a root cause from OpenProject's generic invalid-credentials-or-locked message, and do not use repeated guessed logins as a diagnostic.
3. Make a password change only when the user explicitly requests it. Use the application's supported Rails model validation path (`password` and confirmation followed by a checked save), and report validation errors rather than bypassing policy. Never assume a generic model authentication helper exists across OpenProject versions; inspect the deployed version's supported API before attempting programmatic credential verification.
4. Clear failed-login state only when it is confirmed relevant and authorized. Reload and report only verified account status and counter values; a successful save confirms the database update, not a completed login.
5. Verify sign-in through the intended public route using an approved secure credential-handling path. Distinguish a redirect to second-factor authentication (password was accepted; MFA remains) from a generic rejection. If the same error persists, stop resetting passwords and investigate route/upstream mismatch, account lock state, stale browser autofill/session, and MFA using logs and read-only checks before another mutation.
6. Avoid restarting the whole host or service for a database-backed password change; it should take effect immediately unless the deployment has a demonstrated caching issue.

## Secret handling

- Do not put passwords in shell command arguments, persistent scripts, logs, skill files, or tool output.
- Remove temporary runner scripts from both the host and container after use; prefer a safe input channel that does not expose the secret in process listings or logs.
- Do not echo a password back in the final reply. State that it was updated and remind the user to rotate it if it was disclosed in chat.
- Do not claim the user can sign in until end-to-end access is confirmed; state exactly which layer was verified.
