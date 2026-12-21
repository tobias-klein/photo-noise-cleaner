#!/bin/bash
set -e

if [ -z "$REPO_URL" ] || [ -z "$RUNNER_TOKEN" ]; then
  echo "Error: REPO_URL and RUNNER_TOKEN environment variables must be set."
  exit 1
fi

RUNNER_NAME=${RUNNER_NAME:-"local-ubuntu-$(hostname)"}
RUNNER_LABELS=${RUNNER_LABELS:-"self-hosted,Linux,X64,ubuntu-24.04"}
RUNNER_WORK_DIR=${RUNNER_WORK_DIR:-"_work"}

# Register the runner (skips if already configured in a persistent volume)
if [ ! -f .runner ]; then
  ./config.sh \
    --unattended \
    --url "$REPO_URL" \
    --token "$RUNNER_TOKEN" \
    --name "$RUNNER_NAME" \
    --labels "$RUNNER_LABELS" \
    --work "$RUNNER_WORK_DIR" \
    --replace
fi

# Deregister cleanly on SIGINT / SIGTERM
cleanup() {
  echo "Removing runner from GitHub..."
  ./config.sh remove --unattended --token "$RUNNER_TOKEN"
}
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

./run.sh & wait $!
