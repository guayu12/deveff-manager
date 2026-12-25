#!/bin/sh
set -eu
umask 077

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
. "$root/scripts/linux-release-common.sh"
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || fail 'Usage: prepare-linux-release.sh BASE [RC2_PYTHON]'
check_platform
base=$(CDPATH='' cd -- "$1" && pwd -P)
case "$root" in
    "$base"/incoming/*/*) ;;
    *) fail 'Extract the app into a staging directory under BASE/incoming/.' ;;
esac
(cd "$root" && sha256sum -c --quiet SHA256SUMS)
version=$(cat "$root/VERSION")
case "$version" in
    ''|*[!a-z0-9.-]*|.|..) fail 'Invalid release version.' ;;
esac
[ "$(basename -- "$root")" = "$version" ] || fail 'Staged release name differs from VERSION.'
spec="$root/RUNTIME.json"
pins="$root/backend/requirements-runtime.txt"
checker="$root/scripts/linux-runtime-compat.py"
id=$(runtime_id "$spec")
shared="$base/runtimes/$id"
destination="$base/releases/$version"
lock_preparation "$base"
require_absent "$destination"
require_absent "$root/python"

if [ -e "$shared" ] || [ -L "$shared" ]; then
    [ -d "$shared" ] && [ ! -L "$shared" ] || fail 'Expected a real shared runtime directory.'
    cmp -s "$spec" "$shared/RUNTIME.json" || fail 'Shared runtime metadata differs.'
    verify_runtime "$checker" "$shared/python" "$spec" "$pins"
else
    [ "$#" -eq 2 ] || fail "Install the matching runtime first: $id"
    [ -d "$2" ] && [ ! -L "$2" ] && [ -x "$2/bin/python3.12" ] ||
        fail 'The rc2 Python source must be a real directory with bin/python3.12.'
    temporary=$(mktemp -d "$base/runtimes/.prepare.XXXXXX")
    cp -pR -- "$2" "$temporary/python"
    verify_runtime "$checker" "$temporary/python" "$spec" "$pins"
    cp -- "$spec" "$temporary/RUNTIME.json"
    mv -- "$temporary" "$shared"
    temporary=
fi

ln -s "../../runtimes/$id/python" "$root/python"
if ! mv -- "$root" "$destination"; then
    rm -- "$root/python"
    fail 'Could not publish the release directory.'
fi
printf '%s\n' "Prepared $destination"
