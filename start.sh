#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() {
  cat <<'EOF'
Usage: ./vordb-setup/start.sh [core|spark|infisical|full]

Run without an argument to select a stack profile interactively.
EOF
}

choose_profile() {
  require_interactive

  printf 'Select the VorDB stack profile to start:\n'
  PS3='Profile: '
  select option in \
    'Core (ArcadeDB + RustFS) - recommended' \
    'Compute (Core + Spark Connect and Sedona jars)' \
    'Secrets (Core + Infisical, PostgreSQL, and Redis)' \
    'Full (all services)' \
    'Cancel'; do
    case "${REPLY}" in
      1) SELECTED_PROFILE=core ;;
      2) SELECTED_PROFILE=spark ;;
      3) SELECTED_PROFILE=infisical ;;
      4) SELECTED_PROFILE=full ;;
      5) printf 'Cancelled.\n'; exit 0 ;;
      *) printf 'Choose an option from 1 to 5.\n' >&2; continue ;;
    esac
    break
  done
}

case "${1:-}" in
  "")
    choose_profile
    ;;
  -h|--help)
    usage
    exit 0
    ;;
  core|spark|infisical|full)
    SELECTED_PROFILE="$1"
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac

require_docker
ensure_state_volume
ensure_data_directories
ensure_env_file

printf 'Starting VorDB profile: %s\n' "${SELECTED_PROFILE}"
case "${SELECTED_PROFILE}" in
  core)
    vordb_compose up --detach
    ;;
  spark)
    vordb_compose --profile spark up --detach
    ;;
  infisical)
    vordb_compose --profile infisical up --detach
    ;;
  full)
    vordb_compose --profile spark --profile infisical up --detach
    ;;
esac

python3 "${SCRIPT_DIR}/ensure_database.py"

vordb_compose --profile '*' ps

printf '\nAvailable endpoints:\n'
printf '  ArcadeDB Studio/API: http://127.0.0.1:2480\n'
printf '  RustFS S3 API:       http://127.0.0.1:9000\n'
printf '  RustFS Console:      http://127.0.0.1:9001/rustfs/console/\n'
if [[ "${SELECTED_PROFILE}" == "spark" || "${SELECTED_PROFILE}" == "full" ]]; then
  printf '  Spark Connect:       sc://127.0.0.1:15002\n'
fi
if [[ "${SELECTED_PROFILE}" == "infisical" || "${SELECTED_PROFILE}" == "full" ]]; then
  printf '  Infisical:           http://127.0.0.1:8080\n'
fi
