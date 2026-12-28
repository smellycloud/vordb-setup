#!/usr/bin/env bash

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

require_docker
require_interactive

printf 'Select the destroy behavior:\n'
PS3='Destroy: '
select option in \
  'Remove containers and keep data - recommended' \
  'Remove containers, data, and generated secrets' \
  'Cancel'; do
  case "${REPLY}" in
    1)
      vordb_compose --profile '*' down --remove-orphans
      printf 'VorDB containers removed. Data and generated secrets were preserved.\n'
      exit 0
      ;;
    2)
      printf 'This permanently deletes all VorDB database, object-store, Infisical, and generated-secret data.\n'
      read -r -p 'Type DELETE to continue: ' confirmation
      [[ "${confirmation}" == "DELETE" ]] || {
        printf 'Cancelled.\n'
        exit 0
      }

      backup_infisical_postgres
      vordb_compose --profile '*' stop
      backup_rustfs_data
      vordb_compose --profile '*' down --volumes --remove-orphans
      hdiutil detach "${VORDB_STATE_VOLUME}" >/dev/null 2>&1 || true
      rm -f -- "${VORDB_STATE_IMAGE}"
      rm -rf -- "${VORDB_DATA_DIR}"
      rm -f -- "${VORDB_ENV_FILE}"
      printf 'VorDB containers and persistent local state were deleted.\n'
      exit 0
      ;;
    3)
      printf 'Cancelled.\n'
      exit 0
      ;;
    *)
      printf 'Choose an option from 1 to 3.\n' >&2
      ;;
  esac
done
