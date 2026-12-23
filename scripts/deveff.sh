#!/bin/sh
set -eu

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
state_dir=${DEVEFF_STATE_DIR:-"$repo_dir"}
case "$state_dir" in
    /*) ;;
    *) state_dir="$PWD/$state_dir" ;;
esac
export DEVEFF_STATE_DIR="$state_dir"
if [ -z "${DEVEFF_ENV_FILE:-}" ] && [ -f "$state_dir/config/deveff.env" ]; then
    export DEVEFF_ENV_FILE="$state_dir/config/deveff.env"
fi
export PYTHONUTF8=1
python_bin=${DEVEFF_PYTHON:-"$repo_dir/backend/.venv/bin/python"}
cd "$repo_dir/backend"
exec "$python_bin" -m app.cli "$@"
