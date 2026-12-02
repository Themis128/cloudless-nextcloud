#!/usr/bin/env bash
# Read-only Nextcloud auth-token resilience audit for the OMV Docker deployment.
# Never prints token/password column values — only metadata and boolean state.
set -euo pipefail

MODE="${1:-all}"
NC_CONTAINER="${NC_CONTAINER:-nextcloud}"
DB_CONTAINER="${DB_CONTAINER:-nextcloud-db}"

usage() {
  cat <<'EOF'
usage: nextcloud_auth_token_audit.sh [tokens|patch|logs|all]

Environment overrides:
  NC_CONTAINER  Nextcloud container name (default: nextcloud)
  DB_CONTAINER  Postgres container name (default: nextcloud-db)

The script is read-only. It intentionally does not select oc_authtoken.token
or oc_authtoken.password and never prints app-password values.
EOF
}

case "$MODE" in tokens|patch|logs|all) ;; -h|--help|help) usage; exit 0 ;; *) usage >&2; exit 2 ;; esac

need_container() {
  local name="$1"
  if ! docker ps --format '{{.Names}}' | grep -Fxq "$name"; then
    echo "ERROR container_not_running: $name" >&2
    return 1
  fi
}

psql_meta() {
  local sql="$1"
  local db_user db_name
  db_user="$(docker exec "$DB_CONTAINER" sh -lc 'printf %s "${POSTGRES_USER:-postgres}"')"
  db_name="$(docker exec "$DB_CONTAINER" sh -lc 'printf %s "${POSTGRES_DB:-postgres}"')"
  docker exec "$DB_CONTAINER" psql -U "$db_user" -d "$db_name" -P pager=off -c "$sql"
}

tokens() {
  need_container "$DB_CONTAINER"
  echo '=== oc_authtoken invalid-state summary (metadata only) ==='
  psql_meta "SELECT password_invalid, count(*) AS tokens FROM oc_authtoken GROUP BY password_invalid ORDER BY password_invalid;"
  echo
  echo '=== desktop/mirall + SocialAuto token rows (corrected LIKE quoting) ==='
  psql_meta "SELECT id, uid, name, type, password_invalid, last_check, to_timestamp(last_activity) AS last_activity_at FROM oc_authtoken WHERE name ILIKE '%mirall%' OR name ILIKE '%socialauto%' ORDER BY last_activity DESC LIMIT 30;"
  echo
  echo '=== currently invalid tokens (metadata only) ==='
  psql_meta "SELECT id, uid, name, type, last_check, to_timestamp(last_activity) AS last_activity_at FROM oc_authtoken WHERE password_invalid IS TRUE ORDER BY last_activity DESC LIMIT 30;"
}

patch() {
  need_container "$NC_CONTAINER"
  echo '=== Session.php retry-patch state ==='
  if docker exec "$NC_CONTAINER" sh -lc "grep -q 'Session token credentials check failed once but succeeded on retry' /var/www/html/lib/private/User/Session.php"; then
    echo 'retry_patch=present'
  else
    echo 'retry_patch=absent'
  fi
  docker exec "$NC_CONTAINER" sh -lc "grep -n 'checkPassword\|succeeded on retry\|markPasswordInvalid' /var/www/html/lib/private/User/Session.php | tail -12" || true
  echo
  echo '=== PHP syntax ==='
  docker exec "$NC_CONTAINER" php -l /var/www/html/lib/private/User/Session.php
}

logs() {
  echo '=== recent credential-invalidation log lines (metadata only) ==='
  # nextcloud.log can be very large; tail a bounded window and do not print token values.
  docker exec "$NC_CONTAINER" sh -lc "tail -2000 /var/www/html/data/nextcloud.log 2>/dev/null | grep -E 'Session token credentials are invalid|succeeded on retry|Login failed' | tail -30" || true
}

case "$MODE" in
  tokens) tokens ;;
  patch) patch ;;
  logs) logs ;;
  all) tokens; echo; patch; echo; logs ;;
esac
