#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=hack/lab/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$repo_root"
profile=${1:?expected a lab profile}
report=$profile
case "$profile" in
  database)
    case "${DATABASE_PROFILE:?}" in postgresql|mysql|mariadb|cassandra|influxdb|valkey) ;; *) exit 2 ;; esac
    report=db-$DATABASE_PROFILE ;;
  provider)
    case "${LAB_PROVIDER:?}" in authentik|zitadel) ;; *) exit 2 ;; esac
    report=$LAB_PROVIDER ;;
  saas)
    case "${SAAS_PROVIDER:?}" in auth0|okta) ;; *) exit 2 ;; esac
    report=$SAAS_PROVIDER ;;
  hsm)
    case "${PROFILE:?}" in bouncyhsm|softhsm) ;; *) exit 2 ;; esac
    report=$PROFILE ;;
  identity|eso|pki|transit|ldap|freeipa|groups|rabbitmq|audit|ownership|nethsm) ;;
  *) echo "unknown lab profile" >&2; exit 2 ;;
esac
export LAB_KUBECONFIG=${KUBECONFIG:?run make lab-up first}
export PATH="$repo_root/hack/lab/bin:$PATH"
exec hack/e2e/check-kind.sh "test/lab/$profile" "${RUNNER_TEMP:-$repo_root/.tmp}/lab-reports" "$LAB_CONTEXT" "$report"
