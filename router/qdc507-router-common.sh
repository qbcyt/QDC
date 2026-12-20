. /usr/libexec/qdc507-config.sh
case "$#:${1:-}" in
 0:|1:--print|1:--dry-run) mode=--print;;
 1:--apply) mode=--apply;;
 *) exit 64;;
esac
lock_job "$state_dir/lock"
plan=$(mktemp "$state_dir/plan.XXXXXX")
preimage=$(mktemp "$state_dir/preimage.XXXXXX")
chainimage=$(mktemp "$state_dir/chain.XXXXXX")
trap 'rm -f "$plan" "$preimage" "$chainimage"' EXIT HUP INT TERM
# Failed probes never leak argv, addresses or an nft plan to unattended callers.
state=$(fetch bridge-v6.json) || exit 75
published=$(printf '%s' "$state" | jsonfilter -e '@.ipv6' 2>/dev/null) || exit 75
topology=$(topology "$published") || exit 75
set -- $topology
[ "$#" = 3 ] || exit 75
ALT6=$1; LAN_PREFIX=$3
nft -s -a list table inet fw4 > "$preimage" 2>/dev/null || exit 75
before=$(sha256sum "$preimage" | awk '{print $1}')
rule() {
 chain=$1; tag=$2; expression=$3; required=$4
 present=$(awk -v c="$chain" 'BEGIN{found=0} $1=="chain" && $2==c && $3=="{" {found=1} END{print found}' "$preimage" 2>/dev/null) || return 75
 if [ "$present" != 1 ]; then
  [ "$required" = optional ] && return 0
  return 75
 fi
 nft -s -a list chain inet fw4 "$chain" > "$chainimage" 2>/dev/null || return 75
 awk -v c="$chain" -v t="$tag" '
 index($0,"comment \""t"\"") { if($NF!~/^[0-9]+$/ || ++n>32)exit 65; print "delete rule inet fw4 "c" handle "$NF }' "$chainimage" >> "$plan" || return 75
 printf 'insert rule inet fw4 %s %s counter %s comment "%s"\n' "$chain" "$expression" "$VERDICT" "$tag" >> "$plan"
}
finish() {
 [ -s "$plan" ] || exit 75
 if [ "$mode" = --print ]; then awk '/^insert /{print "insert", $5, $NF} /^delete /{print "replace", $5}' "$plan"; return; fi
 nft -c -f "$plan" >/dev/null 2>&1 || exit 75
 # Avoid pipeline status hiding a failed table read.
 nft -s -a list table inet fw4 > "$preimage" 2>/dev/null || exit 75
 current=$(sha256sum "$preimage" | awk '{print $1}')
 [ "$current" = "$before" ] || exit 75
 nft -f "$plan" >/dev/null 2>&1 || exit 75
}
