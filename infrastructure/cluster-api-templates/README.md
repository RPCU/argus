# cluster-api-templates

Reusable **Cluster API ClusterClass** (`openstack-default`) and its base
templates for spinning up OpenStack-backed Kubernetes clusters with CAPO.

The design goal: **creating a new cluster should be a small, copy-paste-edit
`Cluster` CR that sets a handful of variables** — never a fork of these
templates. Everything cluster-specific is a ClusterClass _variable_ injected
into the (immutable) base templates by _patches_.

## File layout

```
cluster-api-templates/
├── kustomization.yaml          # ties everything together
├── namespace.yaml              # mgmt namespace
├── clusterclass.yaml           # ClusterClass "openstack-default": variables + patches
├── README.md                   # this file
└── templates/
    ├── controlplane.yaml       # KubeadmControlPlaneTemplate   openstack-default-control-plane-v1
    ├── controlplane-v2.yaml    # …-control-plane-v2 (kubelet reservations + CM node-monitor timers)
    ├── controlplane-v3.yaml    # …-control-plane-v3 (ECDSA-P256 control-plane certs)
    ├── controlplane-v4.yaml    # …-control-plane-v4 (broken --watch-cache-sizes, superseded)
    ├── controlplane-v5.yaml    # …-control-plane-v5 (removed broken flag) — CURRENT
    ├── bootstrap.yaml          # KubeadmConfigTemplate         openstack-default-worker-v1
    ├── infracluster.yaml       # OpenStackClusterTemplate      openstack-default-cluster-v1
    └── machines.yaml           # OpenStackMachineTemplate x2   openstack-default-{control-plane,worker}-v1
```

The OpenStack credentials secret (`mgmt-cloud-config`) that the hardcoded
`identityRef` consumes is **not** created here. It is synced by a separate Flux
Kustomization, `infrastructure/capo-identity/` (SecretStore + ExternalSecret),
so a credential-plumbing failure cannot abort the apply that creates the
ClusterClass templates. See that directory and the section below.

The live `Cluster` CR that consumes this class lives separately at
`clusters/mgmt/clusters/mgmt.yaml` (it is environment state, not a reusable
template).

## Variables (the customisation surface)

Set these in a `Cluster` `spec.topology.variables`:

| Variable                       | Required | Default           | Purpose                                                         |
| ------------------------------ | -------- | ----------------- | --------------------------------------------------------------- |
| `identityRef`                  | yes      | —                 | Secret (`name` + `cloudName`) holding the OpenStack clouds.yaml |
| `externalNetworkId`            | yes      | —                 | ID of the external / floating-IP network                        |
| `imageName`                    | yes      | —                 | Glance image name used for all machines                         |
| `managedSubnetCIDR`            | no       | `192.168.1.0/24`  | CIDR for the managed node subnet                                |
| `managedSubnetAllocationPools` | no       | `.11`–`.254`      | DHCP allocation ranges (leaves low IPs free for manual ports)   |
| `controlPlaneFlavor`           | no       | `large`           | OpenStack flavor for control-plane machines                     |
| `workerFlavor`                 | no       | `xlarge`          | OpenStack flavor for worker machines (per-pool overridable)     |
| `sshKeyName`                   | no       | `""` (off)        | Existing OpenStack keypair to inject (patch disabled if empty)  |
| `apiServerFloatingIP`          | no       | auto-allocated    | Pin a specific floating IP to the API server LB                 |
| `oidc`                         | no       | `{enabled:false}` | kube-apiserver OIDC via the shared Zitadel "kubernetes" client  |

Topology-level knobs that are _not_ class variables (set them directly under
`spec.topology`): Kubernetes `version`, control-plane `replicas`, and each
`machineDeployments[].replicas`.

### Multiple worker pools with different flavors

> Applies to **both** ClusterClasses — `openstack-default` and `openstack-kamaji`
> share the same `default-worker` class and `workerFlavor` patch.

`workerFlavor` is a normal class variable, and the `workerFlavor` patch targets
the `default-worker` machine-deployment class. CAPI lets you instantiate the
**same class any number of times** as separate `machineDeployments` and
**override** a class variable per-pool via `variables.overrides`. So you do not
need extra worker classes to mix flavors — just add more `machineDeployments`
entries and override `workerFlavor` on each:

```yaml
workers:
  machineDeployments:
    # General-purpose pool — uses the class default workerFlavor (xlarge)
    - class: default-worker
      name: md-general
      replicas: 3
    # Memory-optimised pool — overrides the flavor for THIS pool only
    - class: default-worker
      name: md-bigmem
      replicas: 2
      variables:
        overrides:
          - name: workerFlavor
            value: xxlarge
    # GPU pool — different flavor again
    - class: default-worker
      name: md-gpu
      replicas: 1
      variables:
        overrides:
          - name: workerFlavor
            value: gpu-a100
```

Each pool becomes its own `MachineDeployment` with independent `replicas`,
flavor, scaling, and rolling-update lifecycle. A pool that omits the override
inherits the top-level `workerFlavor` (or the class default `xlarge`). Any
other class variable that targets `default-worker` — e.g. `imageName`,
`sshKeyName` — can be overridden the same way for heterogeneous pools.

> Per-pool `variables.overrides` only work for variables whose patch selects the
> worker class. `controlPlaneFlavor` cannot be overridden per worker pool (it
> targets the control plane); cluster-wide values like `externalNetworkId` are
> not per-pool either.

### kube-apiserver OIDC (`oidc`)

The `oidc` object variable wires the control-plane apiserver to the **shared
Zitadel "kubernetes" OIDC client** (`clusters/openstack/crossplane/zitadel/oidc-apps.yaml`).
That Zitadel `Oidc` app is a **public / native client using PKCE with NO client
secret**: the kube-apiserver only validates ID tokens against the issuer +
clientID (it never does a client-credential exchange), and `kubectl oidc-login`
(kubelogin) performs the auth-code + PKCE flow from the user's machine. Because
there is no secret, the app has no `writeConnectionSecretToRef` and nothing
needs to be plumbed into the mgmt cluster.

When `oidc.enabled: true`, an `enabledIf` patch appends these apiserver
`extraArgs`: `--oidc-issuer-url`, `--oidc-client-id`, `--oidc-username-claim`,
`--oidc-username-prefix`, `--oidc-groups-claim`, `--oidc-groups-prefix`.

| Field            | Default                                 | Purpose                                   |
| ---------------- | --------------------------------------- | ----------------------------------------- |
| `enabled`        | `false`                                 | Inject the `--oidc-*` flags               |
| `issuerURL`      | `https://rpcu-gabeck.eu1.zitadel.cloud` | OIDC issuer (the Zitadel instance)        |
| `clientID`       | `""`                                    | Client ID of the Zitadel "kubernetes" app |
| `usernameClaim`  | `sub`                                   | ID-token claim → Kubernetes username      |
| `usernamePrefix` | `""`                                    | Username prefix (empty — see groups note) |
| `groupsClaim`    | `groups`                                | ID-token claim → Kubernetes groups        |
| `groupsPrefix`   | `""`                                    | Group prefix (empty — bare group names)   |

**clientID must be copied by hand**: Zitadel generates the Client ID when it
creates the `Oidc` app, so it cannot be known declaratively up front. Read it
off the app (or its status/the Zitadel console) and paste it into the cluster's
`oidc.clientID`, then flip `enabled: true`. Do **not** enable with an empty
`clientID` — the apiserver would start with a broken `--oidc-client-id` flag.
Enabling/disabling rolls the control-plane machines (apiserver flag change).

### Group mapping & RBAC

The `kubernetes` Zitadel project defines `kube-user` / `kube-admin` roles
(`clusters/openstack/crossplane/zitadel/roles.yaml`). The shared Zitadel
**`groupsClaim` Action** (`clusters/openstack/crossplane/zitadel/actions.yaml`)
collects each user's granted project role keys and writes them into the token's
`groups` claim as **bare names** (e.g. `kube-admin`, `kube-user` — no prefix).

Because the groups arrive bare, the ClusterClass sets an **empty `groupsPrefix`**
so the apiserver presents the Kubernetes group exactly as `kube-admin` /
`kube-user`. The RBAC bindings that grant those groups access live at
**`clusters/mgmt/apps/kubernetes-rbac/`** (applied by the `kubernetes-rbac` Flux
Kustomization):

- `kube-admin` → `cluster-admin` ClusterRole
- `kube-user` → `view` ClusterRole

This mirrors the bealv reference setup (`gitops/apps/kubernetes/crb.yaml` binds
the bare `kube-admin` group to `cluster-admin`). If you set a non-empty
`groupsPrefix`, you must rename the binding subjects to `<prefix>kube-admin`
accordingly.

On **workload clusters**, OIDC access comes from the Sveltos `oidc-rbac`
profile (`infrastructure/sveltos/clusterprofiles/oidc-rbac.yaml`), guarded by
the Kyverno OIDC guardrails (`infrastructure/kyverno/policies/`). Those
guardrails recognise OIDC humans by their username: with `usernameClaim: sub`
and an **empty `usernamePrefix`** the API server presents it as
`https://rpcu-gabeck.eu1.zitadel.cloud#<numeric id>` (an empty prefix counts as
unset, so Kubernetes prepends `<issuer>#`; only `-` disables it). If you change
the issuer, the claim or the prefix, update the `oidc-user` matchCondition in
every policy there, or the guardrails stop applying.

### OpenStack credentials (`identityRef`)

CAPO validates `identityRef` as **required** at admission time, so it must be
present in the base template — it cannot be added purely by a patch. The base
template carries a hardcoded default (`mgmt-cloud-config`, cloud `openstack`).

The ClusterClass `identityRef` variable/patch **overrides** this default when
the topology controller synthesizes the concrete `OpenStackCluster` per-cluster.
So different clusters can still target different OpenStack projects: set
`identityRef` in your `Cluster` CR to point at a different `clouds.yaml`
secret.

The `mgmt` cluster ships with `infrastructure/capo-identity/` (its own Flux
Kustomization), which syncs the manually-placed `capo-variables` secret from
`capo-system` into `mgmt-cloud-config` in the `mgmt` namespace. The default
`Cluster` CR at `clusters/mgmt/clusters/mgmt.yaml` references this secret.
To create clusters in a different OpenStack project, place a separate
`clouds.yaml` secret in `mgmt` (manually or via another ESO sync) and point
your `Cluster`'s `identityRef` at it.

## Creating a new cluster

1. Write a `Cluster` CR referencing `classRef.name: openstack-default`.
2. Set the required variables (`identityRef`, `externalNetworkId`, `imageName`)
   plus any optional overrides.
3. Ensure the referenced identity secret exists in the cluster's namespace.

A minimal example (see `clusters/mgmt/clusters/mgmt.yaml` for a real one):

```yaml
apiVersion: cluster.x-k8s.io/v1beta2
kind: Cluster
metadata:
  name: my-cluster
  namespace: mgmt
spec:
  clusterNetwork:
    pods:
      cidrBlocks: ["10.244.0.0/16"]
    serviceDomain: cluster.local
  topology:
    classRef:
      name: openstack-default
    version: v1.35.4
    controlPlane:
      replicas: 3
    workers:
      machineDeployments:
        - class: default-worker
          name: md-0
          replicas: 3
        # Optional extra pool with a different flavor (see "Multiple worker
        # pools with different flavors" above):
        # - class: default-worker
        #   name: md-bigmem
        #   replicas: 2
        #   variables:
        #     overrides:
        #       - name: workerFlavor
        #         value: xxlarge
    variables:
      - name: identityRef
        value: { name: my-cloud-config, cloudName: openstack }
      - name: externalNetworkId
        value: <external-network-uuid>
      - name: imageName
        value: hephaestus-kaas-25.11-v1.35.4
```

## ⚠️ Immutability & the `-vN` rotation workflow

CAPI treats the `spec.template.spec` of these template kinds as **immutable**
once a `ClusterClass` references them:

- `KubeadmControlPlaneTemplate`
- `KubeadmConfigTemplate`
- `OpenStackClusterTemplate`
- `OpenStackMachineTemplate`

You **cannot** edit a `-v1` in place to change machine flavors-by-hand, kubelet
args, security groups, etc. on a live cluster — the topology controller will
reject or fail to roll the change.

If the field is already driven by a **variable/patch** (flavor, image, subnet,
SSH key, floating IP, …) just change the value in the `Cluster` CR — no rotation
needed. For anything **not** covered by a patch, rotate the template:

1. Copy the template block to a new resource with a bumped suffix, e.g.
   `openstack-default-control-plane-v2`, and make your edit there. Keep `-v1`
   until the migration is done.
2. Add the new file to `kustomization.yaml`.
3. Point the matching `templateRef` in `clusterclass.yaml` at `-v2`.
4. Flux applies it; the topology controller performs a rolling replacement of
   the affected machines (control-plane or the worker `MachineDeployment`).
5. Once everything has rolled and is healthy, delete the now-unreferenced
   `-v1` resource and its entry in `kustomization.yaml`.

This keeps the change explicit, auditable, and safely rolled out via GitOps.

## Notes

- The `managedSecurityGroups` block in `infracluster.yaml` opens the Cilium
  data-plane (VXLAN 8472, health 4240, Hubble 4244, ICMP) on top of
  `allowAllInClusterTraffic: true`. See the root `AGENTS.md` ("CAPO managed
  security groups must open the Cilium overlay") for why this is mandatory.
- `infracluster.yaml` now also carries `openstack-default-cluster-v2`, which is
  identical to `-v1` plus an ingress rule opening the Kubernetes **NodePort
  range (TCP 30000–32767, from `0.0.0.0/0`)**. This is REQUIRED for external
  `type: LoadBalancer` Services on clusters that use the OpenStack CCM + Octavia
  (e.g. mgmt): the Octavia/OVN VIP forwards traffic to `<node IP>:<nodePort>`,
  and CAPO's default managed SGs do not open that range — so without it the LB
  floating IP times out at the TCP layer even though the VIP, floating IP and
  DNS are all correct. The ClusterClass `infrastructure.templateRef` points at
  `-v2`; `-v1` is retained only until the rotation is confirmed, then deleted
  (this is exactly the `-vN` workflow above — an `OpenStackClusterTemplate`
  rotation reconciles the SGs onto the live `OpenStackCluster` without rolling
  machines).
- Machine `flavor`/`image` in `machines.yaml` are deliberate `dummy`
  placeholders — they are always overwritten by patches.
- `controlplane-v5.yaml` (`openstack-default-control-plane-v5`) is the current
  kubeadm template referenced by the ClusterClass.
- `controlplane-v6.yaml` (`openstack-default-control-plane-v6`) is prepared but
  **not yet referenced** by the ClusterClass. It adds apiserver memory-tuning
  flags on top of `-v5`:
  - `--event-ttl=30m` (down from 1h) — events are the highest-churn resource
    in etcd; halving retention reduces both etcd space and apiserver watch-cache
    pressure.
  - `--max-requests-inflight=200` / `--max-mutating-requests-inflight=100`
    (down from 400/200) — caps concurrent in-flight requests to reduce peak
    memory from serialization/deserialization.
  - `--profiling=false` — removes pprof endpoints (minor memory/CPU savings).
    To activate: bump `clusterclass.yaml` and `clusterclass-v1.yaml` to point at
    `-v6`, which triggers a control-plane roll (the `KubeadmControlPlaneTemplate`
    spec is immutable once referenced).
- The current Kamaji ClusterClasses (`clusterclass-kamaji` +
  `clusterclass-kamaji-v1`) point at `openstack-kamaji-control-plane-v8`
  (= `-v7` + tenant apiserver/controller-manager/scheduler requests AND memory
  limits sized from 72h Mimir; `-v7` requested 1Gi for an apiserver using ~2Gi).
  `openstack-kamaji-control-plane-external-v2` (= `-external` + the same
  right-sizing) hosts the tenant control plane on an external cluster via
  `externalClusterReference` + Gateway API; used by `clusterclass-kamaji-external`.
  Rotating either rolls the tenant control-plane Deployment (brief tenant API
  blip). Delete `-v7` / `-external` once every KamajiControlPlane has rolled.
- **Current (2026-12-24): `openstack-kamaji-control-plane-v14` /
  `-external-v8`** = `-v13` / `-external-v7` + kube-apiserver memory limit
  written `6Gi` instead of `6144Mi`. Same amount, but the Kamaji provider stores
  quantities in canonical form, so the topology controller and the provider
  overwrote each other ~2x/s per cluster. Always use canonical quantities in
  these templates. `clusterclass-kamaji`, `-kamaji-v1` and `-kamaji-external`
  point at them.
- `openstack-kamaji-control-plane-v13` /
  `-external-v7` = `-v12` / `-external-v6` + kube-scheduler memory limit
  512Mi (was 256Mi; the production tenant scheduler OOMKilled there twice
  during the kamaji-etcd roll — informer relist after a datastore disruption).
  Delete `-v12` / `-external-v6` once every KamajiControlPlane has rolled.
- `openstack-kamaji-control-plane-v12` /
  `-external-v6` = `-v11` / `-external-v5` + longer leader-election leases
  for kube-controller-manager and kube-scheduler (`--leader-elect-lease-duration=60s`,
  `--leader-elect-renew-deadline=40s`, `--leader-elect-retry-period=5s`; k8s
  defaults are 15s/10s/2s). kamaji-etcd stalls (applies up to ~1s, frequent
  leader elections) outlasted the 10s renew deadline, so both components exited
  with `leaderelection lost` ~1/h on every tenant.
- `openstack-kamaji-control-plane-v11` /
  `-external-v5` = `-v10` / `-external-v4` + more tenant control-plane
  headroom: kube-apiserver CPU request 750m (was 250m) and memory limit 6144Mi
  (was ~4.2Gi; the platform tenant apiserver OOMKilled there every ~20 min),
  controller-manager 100m / 512Mi, scheduler 20m / 256Mi; memory requests
  unchanged.
- `openstack-kamaji-control-plane-v10` /
  `-external-v4` = `-v9` / `-external-v3` + the same relaxed probes on
  `apiServer`, `controllerManager` and `scheduler`. The CAPI Kamaji provider
  (v0.21.0) only copies probes to the TenantControlPlane when
  `deployment.probes` AND all three component `probes` are set; `-v9` /
  `-external-v3` set only `deployment.probes`, so every tenant silently kept
  Kamaji's 1s / 3x defaults. Verify with
  `kubectl get tenantcontrolplane -A -o custom-columns=N:.metadata.name,P:.spec.controlPlane.deployment.probes`.
  Delete `-v9` / `-external-v3` once every KamajiControlPlane has rolled.
- `openstack-kamaji-control-plane-v9` /
  `-external-v3` = `-v8` / `-external-v2` + relaxed `deployment.probes`
  (startup up to 5min, 5s timeouts; Kamaji's 1s / 3x10s defaults crashloop a
  tenant apiserver that can't finish `rbac/bootstrap-roles` in 30s on a
  CPU-contended host) and apiserver CPU request 250m. Delete `-v8` /
  `-external-v2` once every KamajiControlPlane has rolled.
