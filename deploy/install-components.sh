#!/bin/sh
# Installs only portable components. Service start and Asterisk setup are manual.
set -eu
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$base/release.py" install "$@"
