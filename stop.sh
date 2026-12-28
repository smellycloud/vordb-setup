#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<'EOF'
Usage: ./vordb-setup/stop.sh [all|arcadedb|rustfs|spark|infisical]

Run without an argument to select what to stop interactively.
EOF
}

choose_target() {
  require_interactive

  printf 'Select what to stop (data remains intact):\n'
  PS3='Stop: '
  select option in \
    'All VorDB services - recommended' \
    'ArcadeDB' \
    'RustFS' \
    'Spark Connect' \
    'Infisical, PostgreSQL, and Redis' \
    'Cancel'; do
    case "${REPLY}" in
      1) STOP_TARGET=all ;;
      2) STOP_TARGET=arcadedb ;;
      3) STOP_TARGET=rustfs ;;
      4) STOP_TARGET=spark ;;
      5) STOP_TARGET=infisical ;;
      6) printf 'Cancelled.\n'; exit 0 ;;
      *) printf 'Choose an option from 1 to 6.\n' >&2; continue ;;
    esac
    break
  done
}

case "${1:-}" in
  "")
    choose_target
    ;;
  -h|--help)
    usage
    exit 0
    ;;
  all|arcadedb|rustfs|spark|infisical)
    STOP_TARGET="$1"
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac

require_docker

case "${STOP_TARGET}" in
  all)
    backup_infisical_postgres
    vordb_compose --profile '*' stop
    backup_rustfs_data
    ;;
  arcadedb)
    vordb_compose stop arcadedb
    ;;
  rustfs)
    vordb_compose stop rustfs
    backup_rustfs_data
    ;;
  spark)
    vordb_compose --profile spark stop spark-connect
    ;;
  infisical)
    backup_infisical_postgres
    vordb_compose --profile infisical stop infisical infisical-redis infisical-db
    ;;
esac

vordb_compose --profile '*' ps --all
