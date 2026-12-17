#!/usr/bin/env bash
# Build the image while kind starts. Always join setup so cleanup sees its ownership flag.
set -euo pipefail
case ${1:-} in IMAGE|E2E_IMG) image_var=$1 ;; *) exit 2 ;; esac
image=${!image_var}
mkdir -p "${ARTIFACTS_DIR:?}"
(
  make create-test-e2e || exit 1
  echo 'created=true' >> "${GITHUB_OUTPUT:?}"
  hack/ci/kind-mirror.sh "${KIND_CLUSTER:?}" || exit 1
  make helm yq
) >"$ARTIFACTS_DIR/setup.log" 2>&1 &
setup_pid=$!
build_status=0
make docker-build-host IMG="$image" || build_status=$?
setup_status=0
wait "$setup_pid" || setup_status=$?
cat "$ARTIFACTS_DIR/setup.log"
(( setup_status == 0 && build_status == 0 )) || exit 1
image=$(hack/ci/local-image.sh "$image")
bin/kind load docker-image "$image" --name "$KIND_CLUSTER"
echo "$image_var=$image" >> "${GITHUB_ENV:?}"
