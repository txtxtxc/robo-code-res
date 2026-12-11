#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
config="${UBUNTU_EDITION_CONFIG:-ubuntu_edition/config.json}"
args=(probe-physbrain --live)
if [ -f "$config" ]; then
  args+=(--config "$config")
fi
exec bash ubuntu_edition/scripts/run.sh "${args[@]}" "$@"
