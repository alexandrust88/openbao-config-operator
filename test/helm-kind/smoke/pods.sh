#!/usr/bin/env bash
set -euo pipefail

kubectl -n "$NAMESPACE" get pods -l "app.kubernetes.io/instance=$NAMESPACE" -o json |
  jq -e --arg image "$RELEASE_IMAGE" '
    (.items | length > 0) and all(.items[];
      .metadata.deletionTimestamp == null and .status.phase == "Running" and
      [.status.conditions[] | select(.type == "Ready") | .status] == ["True"] and
      [.spec.containers[] | select(.name == "manager") | .image] == [$image] and
      [.status.containerStatuses[] | select(.name == "manager") | .ready] == [true])' >/dev/null || {
    echo "Expected all manager pods to be Ready with $RELEASE_IMAGE" >&2
    exit 1
  }
