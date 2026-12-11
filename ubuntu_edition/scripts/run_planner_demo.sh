#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ ! -x .venv-ubuntu/bin/python ]; then
  echo "请先运行 bash ubuntu_edition/scripts/setup.sh" >&2
  exit 1
fi
exec .venv-ubuntu/bin/python -m visual_language_agent.planner_demo "$@"
