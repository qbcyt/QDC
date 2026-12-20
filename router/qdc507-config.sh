# OpenWrt root-owned local JSON. Never source configuration as shell code.
set -eu
umask 077
export LC_ALL=C
state_dir=/var/run/qdc507-router
check_private_file() {
 [ ! -L "$1" ] && [ -f "$1" ] && [ "$(stat -c %u "$1")" = 0 ] && [ "$(stat -c %a "$1")" = 600 ]
}
[ ! -L "$state_dir" ] || exit 65
if [ ! -e "$state_dir" ]; then mkdir -m 700 "$state_dir" || exit 75; fi
[ -d "$state_dir" ] && [ "$(stat -c %u "$state_dir")" = 0 ] && [ "$(stat -c %a "$state_dir")" = 700 ] || exit 65
cfg=/etc/qdc-router.json
check_private_file "$cfg" || exit 65
field() {
 value=$(jsonfilter -i "$cfg" -e "@.$1" 2>/dev/null) || return 65
 case "$value" in ''|*REPLACE*|*[!a-zA-Z0-9./:_-]*) return 65;; esac
 printf '%s' "$value"
}
BASE=$(field state_base)
case "$BASE" in http://?*|https://?*) ;; *) exit 65;; esac
LAN=$(field lan_interface)
SUFFIX=$(field bridge_suffix)
printf '%s\n' "$SUFFIX" | grep -Eq '^[a-fA-F0-9]{8}$' || exit 65
fetch() {
 curl -q -fsS --connect-timeout 2 --max-time 5 "$BASE/$1" 2>/dev/null
}
topology() {
 ip -6 -o addr show dev "$LAN" scope global 2>/dev/null |
 awk -v published="$1" -v suffix="$SUFFIX" -f /usr/libexec/qdc507-topology.awk 2>/dev/null
}
lock_job() {
 if [ -e "$1" ] || [ -L "$1" ]; then check_private_file "$1" || exit 65; fi
 exec 9>>"$1"
 flock -n 9 || exit 75
 if [ -e "$state_dir/maintenance" ] || [ -L "$state_dir/maintenance" ]; then
   check_private_file "$state_dir/maintenance" || exit 65
   [ "$mode" = --print ] || exit 75
 fi
}
