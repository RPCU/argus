"""Prefers the hypervisor with the most real room, pods included.

Nova only knows its VMs, but the hypervisors also run OpenStack and Ceph as
pods. Nova loads every weigher it finds in its nova/scheduler/weights folder,
where this file is mounted. Without metrics it has no opinion, and the other
weighers decide alone.

  memory  what is left once this VM is there: Nova's own count (total - host
          reserve - RAM promised to VMs) minus the pods' peak of the last hours
  cpu     idle share over the last hour
"""
import json
import time
import urllib.parse
import urllib.request

from oslo_log import log as logging

from nova.scheduler import weights

LOG = logging.getLogger(__name__)

PROMETHEUS = "http://kube-prometheus-stack-prometheus.monitoring.svc:9090/api/v1/query"
QUERIES = {
    "total": "max by (node) (node_memory_MemTotal_bytes)",
    "pods": 'max by (node) (max_over_time(container_memory_working_set_bytes{id="/kubepods.slice"}[6h]))',
    "idle": 'avg by (node) (rate(node_cpu_seconds_total{mode="idle"}[1h]))',
}
CACHE = 60  # seconds
MARGIN_MB = 2048  # less than this left counts as full
# On the -1..1 scale below: a full host loses to any other (3 points or more,
# soft anti-affinity gives 2 at most), else keeping copies apart comes first.
MULTIPLIER = 6.0

_cache = {"at": None, "hosts": {}}


def _query(expression):
    url = PROMETHEUS + "?" + urllib.parse.urlencode({"query": expression})
    with urllib.request.urlopen(url, timeout=3) as r:
        result = json.load(r)["data"]["result"]
    return {x["metric"]["node"]: float(x["value"][1]) for x in result}


def _metrics():
    now = time.monotonic()
    if _cache["at"] is None or now - _cache["at"] > CACHE:
        try:
            found = {name: _query(e) for name, e in QUERIES.items()}
            hosts = set.intersection(*(set(v) for v in found.values()))
            _cache["hosts"] = {h: {name: v[h] for name, v in found.items()} for h in hosts}
        except Exception as e:  # a VM must never fail to start because of this
            LOG.warning("no metrics, placing without them: %s", e)
            _cache["hosts"] = {}
        _cache["at"] = now
    return _cache["hosts"]


def _score(host, free_mb, wanted_mb):
    """From 0 (hardly any room) to 1 (empty and idle), or -1 when full."""
    left = free_mb - host["pods"] / 2**20 - wanted_mb
    if left < MARGIN_MB:
        return -1.0
    return (left / (host["total"] / 2**20) + host["idle"]) / 2


class RealLoadWeigher(weights.BaseHostWeigher):
    # Fixed bounds: a small difference must stay a small one.
    minval = -1.0
    maxval = 1.0

    def weight_multiplier(self, host_state):
        return MULTIPLIER

    def _weigh_object(self, host_state, weight_properties):
        return _score(_metrics()[host_state.host], host_state.free_ram_mb, weight_properties.memory_mb)

    def weigh_objects(self, weighed_obj_list, weight_properties):
        known = _metrics()
        if any(o.obj.host not in known for o in weighed_obj_list):
            return [0.0] * len(weighed_obj_list)
        scores = super().weigh_objects(weighed_obj_list, weight_properties)
        LOG.info(
            "real room for %d MB: %s",
            weight_properties.memory_mb,
            ", ".join(f"{o.obj.host} {s:.2f}" for o, s in zip(weighed_obj_list, scores)),
        )
        return scores
