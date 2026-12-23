#!/bin/sh
# kamaji-etcd member bootstrap/rejoin (init container, runs before EVERY start).
#
# The chart starts every member with a fixed --initial-cluster-state=new. That
# is only right for the very first bootstrap. With node-local volumes
# (StorageClass local-path) a member can come back with an EMPTY data dir
# (node replaced, PVC re-created): restarted with `new` it reuses its old
# member ID with no raft log and panics ("tocommit(N) is out of range"). So
# this script decides the state and writes it to $STATE_FILE; the etcd
# container's wrapper (HelmRelease post-render) passes it to etcd.
#
#   data dir has a WAL              -> normal restart (flag ignored by etcd)
#   cluster has quorum              -> rejoin: remove my stale member entry,
#                                      `member add` me, state=existing
#   no quorum, I'm listed unstarted -> initial bootstrap in progress, state=new
#   no quorum, nobody reachable and
#   no peer PVC exists              -> first member of a fresh cluster, new
#   anything else                   -> exit 1 (quorum lost with data gone:
#                                      a human restores from a snapshot)
#
# Never shrinks a cluster below quorum: it only removes its own entry, and only
# when every other member is healthy.
set -eu

DATA_DIR=/var/run/etcd
STATE_FILE=/run/etcd-boot/state
ETCDCTL=/etcd/usr/local/bin/etcdctl
SVC=kamaji-etcd
REPLICAS="${REPLICAS:-3}"
ME="$POD_NAME"
NS="$POD_NAMESPACE"

log() { echo "etcd-rejoin[$ME]: $*" >&2; }

# Cluster domain (mgmt.local / production.local) from the pod's DNS search
# list ("svc.<domain>"), so one script serves every cluster.
DOMAIN=$(awk '/^search/ { for (i = 2; i <= NF; i++) if ($i ~ /^svc\./) { sub(/^svc\./, "", $i); print $i; exit } }' /etc/resolv.conf)
[ -n "$DOMAIN" ] || {
  log "cannot derive the cluster domain from /etc/resolv.conf"
  exit 1
}

url() { echo "https://$1.$SVC.$NS.svc.$DOMAIN:$2"; }
MY_PEER_URL=$(url "$ME" 2380)

if [ -d "$DATA_DIR/member/wal" ]; then
  log "data dir present: normal restart"
  echo existing >"$STATE_FILE"
  exit 0
fi

PEERS=""
i=0
while [ "$i" -lt "$REPLICAS" ]; do
  n="$SVC-$i"
  [ "$n" = "$ME" ] || PEERS="$PEERS,$(url "$n" 2379)"
  i=$((i + 1))
done
PEERS="${PEERS#,}"

ctl() {
  "$ETCDCTL" --cacert=/client/ca.crt --cert=/client/tls.crt --key=/client/tls.key \
    --dial-timeout=5s --command-timeout=30s "$@"
}

# Linearizable member list = the cluster has quorum.
if members=$(ctl --endpoints="$PEERS" member list -w simple 2>/dev/null); then
  # Format: ID, STATUS, NAME, PEER ADDRS, CLIENT ADDRS, IS LEARNER
  mine=$(echo "$members" | awk -F', ' -v u="$MY_PEER_URL" '$4 == u')
  if [ -n "$mine" ] && [ "$(echo "$mine" | awk -F', ' '{print $2}')" = "unstarted" ]; then
    log "already re-added by an earlier attempt, joining"
    echo existing >"$STATE_FILE"
    exit 0
  fi
  if [ -n "$mine" ]; then
    # Removing my entry turns 3 members into 2 (quorum 2): every OTHER member
    # must be healthy first, or the remove itself loses quorum.
    for ep in $(echo "$PEERS" | tr ',' ' '); do
      ctl --endpoints="$ep" endpoint health >/dev/null 2>&1 || {
        log "peer $ep unhealthy: refusing to remove my stale entry yet (retrying via restart)"
        exit 1
      }
    done
    id=$(echo "$mine" | awk -F', ' '{print $1}')
    log "empty data dir but member $id is registered: removing it"
    ctl --endpoints="$PEERS" member remove "$id"
  fi
  log "adding myself back as $MY_PEER_URL"
  ctl --endpoints="$PEERS" member add "$ME" --peer-urls="$MY_PEER_URL" >/dev/null
  echo existing >"$STATE_FILE"
  exit 0
fi

# No quorum. Initial bootstrap? A peer that is up but alone still answers a
# serializable member list from its local state, which lists me unstarted.
if members=$(ctl --endpoints="$PEERS" member list -w simple --consistency=s 2>/dev/null); then
  status=$(echo "$members" | awk -F', ' -v u="$MY_PEER_URL" '$4 == u {print $2}')
  if [ "$status" = "unstarted" ]; then
    log "initial bootstrap in progress: state=new"
    echo new >"$STATE_FILE"
    exit 0
  fi
  log "no quorum and my member entry was already started: data is gone, refusing (restore from snapshot)"
  exit 1
fi

# Nobody reachable: first member of a brand-new cluster only if no other
# member ever had a volume.
others=$(kubectl -n "$NS" get pvc -o name | grep "^persistentvolumeclaim/data-$SVC-" | grep -cv "/data-$ME\$" || true)
if [ "$others" -eq 0 ]; then
  log "fresh cluster (no peer PVCs): state=new"
  echo new >"$STATE_FILE"
  exit 0
fi
log "no peer reachable but $others peer PVC(s) exist: refusing to bootstrap a second cluster"
exit 1
