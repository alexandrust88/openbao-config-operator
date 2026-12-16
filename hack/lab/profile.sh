#!/usr/bin/env bash
set -euo pipefail
PROFILE=${1:?expected a lab profile}
case "$PROFILE" in
  applications) python3 -Bu hack/lab/scenarios/run.py ;;
  identity)
    hack/lab/identity-up.sh
    hack/lab/identity-test.sh
    hack/lab/identity-browser.sh
    hack/lab/keycloak-test.sh
    ;;
  authentik|zitadel)
    hack/lab/provider-test.sh "$PROFILE"
    ;;
  db-*)
    hack/lab/database-test.sh "${PROFILE#db-}"
    ;;
  transit)
    hack/lab/transit-test.sh
    ;;
  eso)
    make lab-eso
    ;;
  pki)
    make lab-pki
    ;;
  groups) make lab-groups-test ;;
  ownership) make lab-ownership ;;
  rabbitmq) make lab-rabbitmq ;;
  audit) make lab-audit ;;
  freeipa)
    trap 'hack/lab/freeipa/down.sh' EXIT
    make lab-freeipa
    ;;
  ldap)
    make lab-ldap-test
    ;;
  *) exit 2 ;;
esac
