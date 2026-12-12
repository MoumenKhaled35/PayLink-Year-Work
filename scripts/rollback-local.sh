#!/usr/bin/env bash
# Manual rollback.  scripts/rollback-local.sh [tag]   (default: the previous good tag)
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/lib-deploy.sh
source scripts/lib-deploy.sh

CURRENT="$(read_tag last-good-tag)"
TARGET="${1:-$(read_tag previous-tag)}"
if [ -z "$TARGET" ]; then
  echo "No tag given and no previous version recorded in $STATE_DIR/previous-tag." >&2
  exit 2
fi
if ! docker image inspect "paylink-api:$TARGET" >/dev/null 2>&1; then
  echo "Image paylink-api:$TARGET does not exist locally; cannot roll back to it." >&2
  exit 2
fi

echo "Rolling back from ${CURRENT:-unknown} to $TARGET"
export PAYLINK_TAG="$TARGET"
docker compose up -d --no-build --remove-orphans
if wait_healthy; then
  if [ -n "$CURRENT" ] && [ "$CURRENT" != "$TARGET" ]; then
    echo "$CURRENT" > "$STATE_DIR/previous-tag"
  fi
  echo "$TARGET" > "$STATE_DIR/last-good-tag"
  echo "Rollback to $TARGET done: /health OK."
else
  echo "Rollback target $TARGET is not healthy." >&2
  exit 1
fi
