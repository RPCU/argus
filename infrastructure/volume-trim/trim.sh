#!/bin/sh
# Weekly fstrim of the node's CSI block volumes: Ceph keeps the blocks of
# deleted files until then. `trim.sh now` runs once, at once.
set -u
host() {
  command=$1
  shift
  nsenter -t 1 -m -- "/run/current-system/sw/bin/$command" "$@"
}

# 256 MiB at a time: trimming a whole volume at once slowed Ceph enough for
# controllers to lose their leader election (etcd is on Ceph too).
step=268435456
trim() {
  host findmnt -brno TARGET,FSTYPE,SIZE |
    awk '/kubernetes\.io~csi\/[^ ]*\/mount / && ($2 == "ext4" || $2 == "xfs") { print $1, $3 }' |
    while read -r mount size; do
      offset=0
      total=0
      while [ "$offset" -lt "$size" ]; do
        if ! out=$(host fstrim -v -m 1M -o "$offset" -l "$step" "$mount" </dev/null 2>&1); then
          echo "failed: $out"
          break
        fi
        bytes=$(echo "$out" | sed -n 's/.*(\([0-9]*\) bytes).*/\1/p')
        total=$((total + ${bytes:-0}))
        offset=$((offset + step))
        # Longer after real work than over empty or already trimmed space.
        if [ "${bytes:-0}" -gt 0 ]; then sleep 2; else sleep 0.1; fi
      done
      echo "$((total / 1048576)) MiB trimmed: $mount"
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
