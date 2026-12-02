---
name: nextcloud-windows-sync-hygiene
description: >-
  Audit and repair Nextcloud server-side filenames/folder trees that Windows desktop clients cannot sync: case-only sibling collisions (Ops vs ops), Windows-invalid characters/reserved names/trailing dots, and post-fix verification. Use for Nextcloud tray warnings like “local file or folder name clash”, “some files could not be synced”, or before enabling Windows-compatible filenames.
---

# Nextcloud Windows Sync Hygiene

Nextcloud runs on a case-sensitive POSIX filesystem. Windows desktop clients
normally run on case-insensitive NTFS. Therefore the server can legally contain
sibling names such as `Notes/Ops` and `Notes/ops`, while Windows cannot represent
both. The desktop client then reports a local file/folder name clash even though
the account is connected and authentication is healthy.

## Official-source facts

- Nextcloud Windows-compatible filenames documentation: <https://docs.nextcloud.com/server/stable/admin_manual/configuration_files/windows_compatible_filenames.html>
- Nextcloud `files:sanitize-filenames` / `files:windows-compatible-filenames` occ commands: <https://docs.nextcloud.com/server/stable/admin_manual/occ_files.html>
- Nextcloud desktop case-clash issue: <https://github.com/nextcloud/desktop/issues/4103>

Critical nuance from the official docs: enabling Windows-compatible filenames
blocks characters such as `*` and reserved names such as `AUX.txt`, but **does
not enforce case-insensitivity**. It does not prevent `Ops`/`ops` duplicates.
Case-only collisions must be merged or renamed deliberately.

## Tool: read-only audit

Script: `scripts/audit_windows_sync_names.py`

Audit one user's server-side files tree:

```bash
python3 scripts/audit_windows_sync_names.py \
  /srv/dev-disk-by-uuid-fa6231ab-eae7-40ea-a4b6-400f767a89d7/workspace/nextcloud-data/<user>/files \
  --fail-on-findings
```

Audit every user under the Nextcloud data directory:

```bash
python3 scripts/audit_windows_sync_names.py \
  /srv/dev-disk-by-uuid-fa6231ab-eae7-40ea-a4b6-400f767a89d7/workspace/nextcloud-data \
  --json
```

On the OMV host from WSL:

```bash
ssh -i ~/.ssh/id_rsa_win tbaltzakis@100.74.191.58 \
  "python3 /path/to/audit_windows_sync_names.py /srv/dev-disk-by-uuid-fa6231ab-eae7-40ea-a4b6-400f767a89d7/workspace/nextcloud-data --json"
```

The script is read-only. It reports:

- `case-collision`: sibling names differ only by Unicode case folding
- `windows-invalid-name`: forbidden/control characters, reserved device basename,
  trailing dot/space, or overlong component

If pointed at a data directory containing multiple users, it audits each
`<user>/files` tree independently because collisions only matter inside one
sync account.

## Repair procedure for a case-only folder clash

Use WebDAV/Nextcloud semantics where possible. Do not delete either folder until
content is compared and unique files are preserved.

1. Confirm the client is actually connected. A case clash is a sync warning, not
   an authentication failure.
2. List both server-side folders with WebDAV `PROPFIND` or trusted Nextcloud MCP.
3. Inventory the Windows-side folder; it may contain active files that only match
   one casing.
4. Choose one canonical casing. Prefer the folder containing active/current content.
5. Copy or move unique files from the non-canonical folder into the canonical one:
   - compare size+hash before treating files as duplicates;
   - never overwrite same-name files blindly;
   - rename collision variants explicitly if both versions matter.
6. Verify moved content byte-for-byte.
7. Delete the non-canonical folder **only when empty**, preferably through WebDAV
   so Nextcloud filecache/versions/activity stay coherent.
8. Let the desktop client sync or trigger a sync, then inspect the latest client
   sync log. A single stale error in the first post-fix sync can be normal; the
   next clean sync is the verification signal.
9. Re-run the audit script.

Avoid direct server-filesystem edits except as a last resort. They bypass
Nextcloud metadata and require `occ files:scan` reconciliation.

## Server-side prevention

After auditing/backing up, consider enabling Windows-compatible filenames:

```bash
docker exec -u www-data nextcloud php occ files:windows-compatible-filenames --enable
docker exec -u www-data nextcloud php occ files:sanitize-filenames --dry-run
docker exec -u www-data nextcloud php occ files:sanitize-filenames
```

Operational cautions:

- Use `--dry-run` first and inspect renames.
- This prevents many invalid names going forward but does **not** solve case-only
  collisions.
- Enabling writes configuration; ensure config is backed up and writable as
  expected.
- Existing invalid names can still be deleted or renamed even if creation of new
  invalid names is blocked.

## Verification checklist

- `audit_windows_sync_names.py` reports zero findings for the affected account.
- Windows desktop tray icon returns to normal/green sync state.
- Latest Nextcloud client sync log has no recurring `name clash` errors.
- Merged files exist locally and server-side with matching hashes.
- No unintended data loss: unique files from both casings are accounted for.

## 2026-12-02 verified incident pattern

Observed error:

```text
Folder C:\Users\tbaltzakis\Nextcloud\Notes\Ops cannot be created because of a local file or folder name clash!
```

Root cause: server-side lowercase `ops` held the active Slack Ops notes and
matched Windows, while uppercase `Ops` contained one unique file. Correct repair
was to merge that unique file into canonical lowercase `ops`, verify hash, delete
only the empty uppercase folder through WebDAV, then confirm the following sync
was clean. Deleting either folder before inventory would have risked real data.
