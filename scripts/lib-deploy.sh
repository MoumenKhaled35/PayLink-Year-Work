#!/usr/bin/env bash
# Shared helpers for deploy-local.sh and rollback-local.sh (sourced, not executed).
STATE_DIR="${STATE_DIR:-.deploy}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8000/health}"
HEALTH_RETRIES="${HEALTH_RETRIES:-30}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-2}"
CONTAINERS=(paylink-api paylink-notifications-worker paylink-reconciliation-worker)
# shellcheck disable=SC2034  # used by deploy-local.sh
SERVICES=(api notifications-worker reconciliation-worker)
mkdir -p "$STATE_DIR"

# /health answers AND every container reports "healthy" (api + both workers).
healthy() {
  curl -fsS --max-time 5 "$HEALTH_URL" >/dev/null || return 1
  local c
  for c in "${CONTAINERS[@]}"; do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$c" 2>/dev/null)" = "healthy" ] || return 1
  done
}

wait_healthy() {
  local i
  for ((i = 1; i <= HEALTH_RETRIES; i++)); do
    if healthy; then return 0; fi
    sleep "$HEALTH_INTERVAL"
  done
  return 1
}

read_tag() { cat "$STATE_DIR/$1" 2>/dev/null || true; }

# Keep the 3 newest paylink-api images (never the last-good / previous ones): rollback needs them.
prune_images() {
  local keep_a keep_b
  keep_a="$(read_tag last-good-tag)"; keep_b="$(read_tag previous-tag)"
  docker images paylink-api --format '{{.Tag}}' | grep -vE '^(local|<none>)$' | tail -n +4 \
    | grep -vxF -e "$keep_a" -e "$keep_b" | xargs -r -I{} docker rmi "paylink-api:{}" || true
}
