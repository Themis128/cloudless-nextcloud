---
name: nextcloud-token-resilience-ops
description: >-
  Diagnose and contain the Nextcloud app-password/session invalidation incident class where one transient password-check failure sets oc_authtoken.password_invalid=1 and logs out desktop/WebDAV clients. Covers read-only token audits, the Session.php retry-patch state, upstream issue evidence, safe token recovery, and upgrade persistence checks. Use for Nextcloud clients suddenly signed out, WebDAV 503/401, “Session token credentials are invalid”, or password_invalid rows.
---

# Nextcloud Token Resilience Ops

This skill covers the auth-token failure class hit on 2026-12-02: multiple
otherwise-valid app passwords/sessions were invalidated in the same minute around
a Nextcloud/Postgres container restart. Server hashes were current Argon2id, so
this was not the legacy-hash edge case.

## Web-researched upstream facts

Primary upstream issue: <https://github.com/nextcloud/server/issues/58509>
(open, `feature: authentication`).

Relevant confirmations from that issue:

- Reporters on Nextcloud 34.x and 35.0.2.x see valid app passwords become
  `password_invalid = 1` even with local database users and unchanged passwords.
- A detailed test showed the token-stored password was correct and both the token
  password and login password verified independently; a **single transient false**
  from `checkPassword()` was enough to permanently lock the token.
- Resetting `password_invalid` to false makes the same token work again, proving
  the app password itself was not wrong.
- A maintainer commented on 2026-12-02 that more logging is needed and that it is
  an open design question whether one failure should permanently invalidate a token.
- Issue <https://github.com/nextcloud/server/issues/56412> was a distinct
  occ-created-token bug fixed elsewhere; do not assume it covers this intermittent
  database-backend invalidation.

Relevant upstream source behavior (`Session::checkTokenCredentials`):
<https://github.com/nextcloud/server/blob/master/lib/private/User/Session.php>

Current upstream logic retrieves the token password and, if
`$this->manager->checkPassword(...) === false`, calls
`markPasswordInvalid(...)` and logs the session out.

## Hard safety rules

- Never print `oc_authtoken.token`, `oc_authtoken.password`, app passwords, user
  passwords, or secret config values.
- Token row IDs, names, types, timestamps, and `password_invalid` booleans are
  operational metadata and safe to inspect.
- Prefer re-creating/re-authenticating a client token over direct database writes
  when practical.
- If direct `password_invalid` reset is used as incident recovery, scope it to
  exact token IDs and record why the token is known-good.
- Any `Session.php` patch inside the container is temporary unless the deployment
  deliberately persists/binds it. Re-check after every image pull/recreate/upgrade.

## Tool: read-only audit

Script: `scripts/nextcloud_auth_token_audit.sh`

Run on the OMV host:

```bash
./nextcloud_auth_token_audit.sh all
```

From WSL without copying permanently:

```bash
cat scripts/nextcloud_auth_token_audit.sh |
  ssh tbaltzakis@100.74.191.58 'bash -s all'
```

Modes:

- `tokens` — invalid-state summary, corrected `%mirall%`/`%socialauto%` query,
  invalid token metadata
- `patch` — whether the `Session.php` retry patch is present plus PHP lint
- `logs` — bounded recent credential-invalidation log lines
- `all` — all of the above

The script is intentionally read-only.

## Local mitigation used on this host

The applied narrow mitigation retries the password check once before permanent
invalidation:

1. First `checkPassword()` fails.
2. Wait ~250 ms.
3. Retry once.
4. If retry succeeds, log `Session token credentials check failed once but
   succeeded on retry` and keep the token valid.
5. Only if retry also fails, call `markPasswordInvalid()`.

This is narrower than the community suggestion to keep permanent tokens valid
unconditionally. It preserves the security property that a genuinely wrong or
changed password still invalidates the token, while preventing one transient
false negative from poisoning every client.

Verify the patch after upgrades:

```bash
cat scripts/nextcloud_auth_token_audit.sh |
  ssh tbaltzakis@100.74.191.58 'bash -s patch'
```

Expected:

- `retry_patch=present`
- PHP lint reports no syntax errors

Backup from the initial incident lives on the OMV workspace disk as
`Session.php.pre-auth-retry-20261202T181906Z.bak` (host-side backup path under
the workspace directory). Do not rely on the container layer as durable storage.

## Recovery workflow

1. Run the audit. Confirm whether rows are really `password_invalid = t`.
2. Correlate timestamps with container restarts, Postgres restarts, or brief DB
   unavailability.
3. Check whether the retry patch is present. If absent after an upgrade/recreate,
   reapply deliberately and lint before restarting/continuing traffic.
4. For a known-good app password that was invalidated during the incident window,
   either:
   - rotate/re-create the app password and update the client/secret store
     (preferred when rotation is cheap), or
   - reset `password_invalid` for exact token IDs after verifying the credential
     independently (incident recovery only).
5. Verify end-to-end with a real client operation, not just a database row:
   WebDAV `PROPFIND` should return `207 Multi-Status`; desktop client should
   complete a clean sync.
6. Re-run the token audit and watch for recurrence.

## Corrected SQL pattern

A prior diagnostic failed because the LIKE pattern was not quoted. Correct form:

```sql
SELECT id, uid, name, type, password_invalid, last_check,
       to_timestamp(last_activity) AS last_activity_at
FROM oc_authtoken
WHERE name ILIKE '%mirall%'
   OR name ILIKE '%socialauto%'
ORDER BY last_activity DESC
LIMIT 30;
```

Never select the token/password columns.

## Upgrade decision guidance

- Do not assume a minor Nextcloud upgrade fixes this. As of the upstream issue,
  35.0.2.x still had reports and the maintainer described the design question as
  unresolved.
- Before any recreate/upgrade, capture whether `retry_patch=present`.
- After any recreate/upgrade, run `patch` mode. If absent, decide explicitly
  whether to reapply the local mitigation or test unpatched behavior.
- Ideally upstream will add logging and a safer invalidation policy; track
  issue #58509 before removing the local mitigation.

## Verification checklist

- Windows/mirall token rows have `password_invalid = f` and fresh `last_activity`.
- SocialAuto DAV token row has `password_invalid = f` **and** a real WebDAV probe
  returns 207.
- Retry patch survives the current container/image state.
- No new `Session token credentials are invalid` lines after recovery.
- Any direct database recovery is documented with exact IDs/timestamps.
