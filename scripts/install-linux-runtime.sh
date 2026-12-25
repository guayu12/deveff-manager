#!/bin/sh
set -eu
umask 077

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
. "$root/scripts/linux-release-common.sh"
[ "$#" -eq 1 ] || fail 'Usage: install-linux-runtime.sh BASE'
check_platform
base=$(CDPATH='' cd -- "$1" && pwd -P)
(cd "$root" && sha256sum -c --quiet SHA256SUMS)
spec="$root/RUNTIME.json"
id=$(runtime_id "$spec")
[ "$(basename -- "$root")" = "$id" ] || fail 'Runtime directory name differs from RUNTIME.json.'
destination="$base/runtimes/$id"
lock_preparation "$base"
require_absent "$destination"
temporary=$(mktemp -d "$base/runtimes/.install.XXXXXX")
mkdir -- "$temporary/python"
python_bin="$temporary/python/bin/python3.12"
tar -xzf "$root/cpython-aarch64.tar.gz" --strip-components=1 -C "$temporary/python"
PIP_CONFIG_FILE=/dev/null "$python_bin" -IB -m pip --isolated --disable-pip-version-check \
    --no-cache-dir install --no-index --only-binary=:all: --find-links "$root/wheels" \
    --require-hashes -r "$root/requirements-offline.txt"
PIP_CONFIG_FILE=/dev/null "$python_bin" -IB -m pip --isolated --disable-pip-version-check check
verify_runtime "$root/scripts/linux-runtime-compat.py" "$temporary/python" "$spec" "$root/requirements.txt"
cp -- "$spec" "$temporary/RUNTIME.json"
mv -- "$temporary" "$destination"
temporary=
printf '%s\n' "Installed $id"
