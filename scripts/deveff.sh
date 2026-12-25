#!/bin/sh
set -eu

repo_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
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
if [ -f "$repo_dir/RUNTIME.json" ]; then
    root="$repo_dir"
    . "$root/scripts/linux-release-common.sh"
    spec="$root/RUNTIME.json"
    id=$(runtime_id "$spec")
    base=$(CDPATH='' cd -- "$state_dir" && pwd -P)
    shared="$base/runtimes/$id"
    target="../../runtimes/$id/python"
    if ! { [ "$(dirname -- "$root")" = "$base/releases" ] &&
        [ -L "$root/python" ] && [ "$(readlink "$root/python")" = "$target" ] &&
        [ -d "$shared" ] && [ ! -L "$shared" ] &&
        [ -d "$shared/python" ] && [ ! -L "$shared/python" ] &&
        cmp -s "$spec" "$shared/RUNTIME.json"; }; then
        fail 'Prepare the release with its matching shared runtime first.'
    fi
    case "${1:-}" in
        start|init|migrate|serve)
            verify_runtime "$root/scripts/linux-runtime-compat.py" \
                "$shared/python" "$spec" "$root/backend/requirements-runtime.txt"
            ;;
    esac
    python_bin="$shared/python/bin/python3.12"
    export PYTHONDONTWRITEBYTECODE=1
fi
cd "$repo_dir/backend"
exec "$python_bin" -m app.cli "$@"
