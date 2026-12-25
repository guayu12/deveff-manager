#!/bin/sh

fail() { printf '%s\n' "$*" >&2; exit 2; }

runtime_id() {
    id=$(sed -n 's/^  "runtime_id": "\([a-z0-9.-]*\)"[,]*$/\1/p' "$1")
    case "$id" in
        ''|*[!a-z0-9.-]*) fail 'Invalid runtime ID.' ;;
        linux-aarch64-cpython-*) printf '%s\n' "$id" ;;
        *) fail 'Unsupported runtime ID.' ;;
    esac
}

check_platform() {
    [ "$(uname -s)" = Linux ] && [ "$(uname -m)" = aarch64 ] ||
        fail 'DevEff offline runtime requires Linux aarch64.'
}

verify_runtime() {
    checker=$1
    shift
    candidate=$1
    [ -d "$candidate" ] && [ ! -L "$candidate" ] || fail 'Python directory must be local.'
    "$candidate/bin/python3.12" -IB "$checker" "$@"
}

lock_preparation() {
    base=$1
    mkdir -p -- "$base/releases" "$base/runtimes" "$base/run"
    for directory in releases runtimes run; do
        [ ! -L "$base/$directory" ] || fail "Expected a real directory: $directory"
    done
    lock="$base/run/release-prepare.lock"
    mkdir -- "$lock" || fail 'Another release or runtime preparation is active.'
    temporary=
    # shellcheck disable=SC2329
    cleanup() {
        if [ -n "$temporary" ]; then rm -rf -- "$temporary"; fi
        rmdir -- "$lock"
    }
    trap cleanup EXIT
    trap 'exit 1' HUP INT TERM
}

require_absent() {
    [ ! -e "$1" ] && [ ! -L "$1" ] || fail "Already exists: $1"
}
