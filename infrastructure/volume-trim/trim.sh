#!/bin/sh
# Weekly fstrim of the node's CSI block volumes: Ceph keeps the blocks of
# deleted files until then. `trim.sh now` runs once, at once.
set -u
host() {
  command=$1
  shift
  nsenter -t 1 -m -- "/run/current-system/sw/bin/$command" "$@"
}

trim() {
  host findmnt -rno TARGET,FSTYPE |
    awk '/kubernetes\.io~csi\/[^ ]*\/mount / && ($2 == "ext4" || $2 == "xfs") { print $1 }' |
    while read -r mount; do
      host fstrim -v "$mount" </dev/null || echo "failed: $mount"
      sleep "${PAUSE_SECONDS:-30}"
    done
  echo "done"
}

if [ "${1:-}" = now ]; then
  trim
  exit
fi

trap 'exit 0' TERM INT
week=604800
# Sunday 06:00 UTC (the epoch was a Thursday), after the nightly backups, plus
# up to 6h depending on the node's name so that nodes don't all run together.
offset=$(($(printf %s "$NODE_NAME" | cksum | cut -d' ' -f1) % 360 * 60))
target=$((3 * 86400 + 6 * 3600 + offset))
while true; do
  wait_for=$(((target - $(date +%s) % week + week) % week))
  echo "next run in $((wait_for / 3600))h"
  sleep "$wait_for" &
  wait $!
  trim
  sleep 60 &
  wait $!
done
