#!/bin/sh
# Build reviewed third-party source in an empty directory. Never install a module.
set -eu
qdc_patch=no
if [ "${1-}" = "--qdc-patch" ]; then
    qdc_patch=yes
    shift
fi
if [ "$#" -lt 4 ] || [ "$#" -gt 5 ]; then
    echo "Usage: sh deploy/build-quectel.sh [--qdc-patch] SOURCE_CHECKOUT APPROVED_COMMIT ASTERISK_VERSION EMPTY_BUILD_DIR [ASTERISK_HEADERS]" >&2
    exit 2
fi
source_dir=$1
revision=$2
asterisk_version=$3
build_dir=$4
asterisk_headers=${5-}
if ! printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$' ||
    ! printf '%s\n' "$asterisk_version" | grep -Eq '^[0-9]{1,2}(\.[0-9]{1,3}){0,2}$'; then
    echo "Use a full reviewed commit and numeric Asterisk version" >&2
    exit 2
fi
if [ "$qdc_patch" = yes ]; then
    [ "$revision" = 3d45c7f072131296a7e3c1a4faf5bb18751dbd87 ] ||
        { echo "The QDC patch requires the pinned source revision" >&2; exit 2; }
fi
[ "$(id -u)" -ne 0 ] || { echo "Build as an unprivileged user" >&2; exit 2; }
[ "$(git -C "$source_dir" rev-parse --verify HEAD)" = "$revision" ]
[ -z "$(git -C "$source_dir" status --porcelain --untracked-files=all)" ]
[ -d "$build_dir" ] && [ ! -L "$build_dir" ] && [ -z "$(ls -A "$build_dir")" ]
build_dir=$(cd "$build_dir" && pwd)
if [ -n "$asterisk_headers" ]; then
    asterisk_headers=$(cd "$asterisk_headers" && pwd)
fi
base=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
git -C "$source_dir" archive -o "$archive" "$revision"
tar -xf "$archive" -C "$build_dir"
cd "$build_dir"
if [ "$qdc_patch" = yes ]; then
    patchfile="$base/third_party/chan_quectel/qdc.patch"
    # Git archives can retain CRLF even though normal Git checkouts use LF.
    python3 - "$patchfile" <<'PYCODE'
from pathlib import Path
import sys

for line in Path(sys.argv[1]).read_text().splitlines():
    if line.startswith("--- a/"):
        source = Path(line[6:])
        source.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
PYCODE
    patch -p1 -f -F 0 < "$patchfile"
fi
set -- "--with-astversion=$asterisk_version" "DESTDIR=$build_dir"
if [ -n "$asterisk_headers" ]; then
    set -- "$@" "--with-asterisk=$asterisk_headers"
fi
./bootstrap
./configure "$@"
make
test -f chan_quectel.so
echo "Built chan_quectel.so; verify module loading and modem behavior on the lab host."
