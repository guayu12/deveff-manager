#!/bin/sh
set -eu
umask 077

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
cd "$root"
if [ "$(uname -s)" != Linux ] || [ "$(uname -m)" != aarch64 ]; then
    printf '%s\n' 'The bundled runtime requires Linux aarch64.' >&2
    exit 2
fi
sha256sum -c --quiet SHA256SUMS
if [ -e python ] || [ -L python ]; then
    printf '%s\n' 'The release already has a python path. Use a newly extracted release.' >&2
    exit 2
fi
mkdir python
cleanup() { rm -rf -- "$root/python"; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
unset PYTHONHOME PYTHONPATH
tar -xzf runtime/cpython-aarch64.tar.gz --strip-components=1 -C python
python/bin/python3.12 -IB -c 'import platform, sqlite3, ssl; assert platform.machine() == "aarch64"'
PIP_CONFIG_FILE=/dev/null python/bin/python3.12 -IB -m pip --isolated --disable-pip-version-check \
    --no-cache-dir install --no-index --only-binary=:all: --find-links runtime/wheels \
    --require-hashes -r runtime/requirements-offline.txt
PIP_CONFIG_FILE=/dev/null python/bin/python3.12 -IB -m pip --isolated --disable-pip-version-check check
trap - EXIT HUP INT TERM
printf '%s\n' 'DevEff offline runtime installed.'
