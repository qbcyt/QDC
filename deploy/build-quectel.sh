#!/bin/sh
# Build reviewed third-party source in an empty directory. Never install a module.
set -eu
if [ "$#" -ne 4 ]; then
    echo "Usage: sh deploy/build-quectel.sh SOURCE_CHECKOUT APPROVED_COMMIT ASTERISK_VERSION EMPTY_BUILD_DIR" >&2
    exit 2
fi
source_dir=$1
revision=$2
asterisk_version=$3
build_dir=$4
if ! printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$' ||
    ! printf '%s\n' "$asterisk_version" | grep -Eq '^[0-9]{1,2}(\.[0-9]{1,3}){0,2}$'; then
    echo "Use a full reviewed commit and numeric Asterisk version" >&2
    exit 2
fi
[ "$(id -u)" -ne 0 ] || { echo "Build as an unprivileged user" >&2; exit 2; }
[ "$(git -C "$source_dir" rev-parse --verify HEAD)" = "$revision" ]
[ -z "$(git -C "$source_dir" status --porcelain --untracked-files=all)" ]
[ -d "$build_dir" ] && [ ! -L "$build_dir" ] && [ -z "$(ls -A "$build_dir")" ]
build_dir=$(cd "$build_dir" && pwd)
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
git -C "$source_dir" archive -o "$archive" "$revision"
tar -xf "$archive" -C "$build_dir"
cd "$build_dir"
./bootstrap
./configure --with-astversion="$asterisk_version" DESTDIR="$build_dir"
make
test -f chan_quectel.so
echo "Built chan_quectel.so; verify ABI and license before installing on the lab host."
