#!/usr/bin/env bash
# Local deployment with automatic rollback.
#   scripts/deploy-local.sh [tag]      tag defaults to $GITHUB_SHA or the current git commit
# Steps: build tagged image -> docker compose up -d -> wait for /health and container health ->
# on failure bring the previous good version back (docker compose up --no-build) and exit 1.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/lib-deploy.sh
source scripts/lib-deploy.sh

TAG="${1:-${GITHUB_SHA:-$(git rev-parse HEAD)}}"
TAG="${TAG:0:12}"
PREV="$(read_tag last-good-tag)"
echo "Deploying paylink-api:$TAG (previous good version: ${PREV:-none})"

export PAYLINK_TAG="$TAG"
docker compose build
docker compose up -d --remove-orphans

if wait_healthy; then
  if [ -n "$PREV" ] && [ "$PREV" != "$TAG" ]; then
    echo "$PREV" > "$STATE_DIR/previous-tag"
  fi
  echo "$TAG" > "$STATE_DIR/last-good-tag"
  prune_images
  echo "Deployed $TAG: /health OK and all containers healthy."
  exit 0
fi

echo "Health check FAILED for $TAG." >&2
docker compose logs --tail 50 "${SERVICES[@]}" || true
if [ -n "$PREV" ] && [ "$PREV" != "$TAG" ]; then
  echo "Rolling back to $PREV ..." >&2
  export PAYLINK_TAG="$PREV"
  docker compose up -d --no-build --remove-orphans
  if wait_healthy; then
    echo "Rolled back to $PREV (service is healthy). The failed deploy still needs a fix." >&2
  else
    echo "ROLLBACK FAILED: $PREV is not healthy either. Manual action needed." >&2
  fi
else
  echo "No previous good version recorded: nothing to roll back to." >&2
fi
exit 1
