# Argus Project Guide for AI Agents

## ⚠️ CRITICAL INSTRUCTIONS FOR AI AGENTS

1. **Git/deploy policy — agents MAY branch, commit, push, open/rebase PRs,
   merge to `main` and `flux reconcile` when needed** (see Git Workflow).
   **For a big change, wait for the user's approval before merging to
   `main`** (merge = deploy).
2. **Documentation policy — ALWAYS update this file when you change the
   project.** Add/update the relevant Section 1 entry, versions, directory
   structure, and the "Last Updated" line, in the same request you ask to commit.

## Git Workflow

Based on [didactiklabs/nixbook](https://github.com/didactiklabs/nixbook.git).

Agents may run this whole workflow on their own (branch, commit, push, PR,
rebase, merge to `main`, `flux reconcile`, cleanup). **Exception: for a big
change, stop once the PR is open and rebased, and merge only after the user
approves.**

1. **Branch** — Never commit on `main`. Always create a dedicated feature branch first (`git checkout -b <branch-name>` from `main`), with a descriptive branch name.
2. **Commit** — Commit the changes on that branch after validating them (`kustomize build` of every touched path, pre-commit hooks). Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore(deps):`, `refactor:`, `chore:`).
3. **PR** — Push the branch and open a Pull Request against `main` (`git push -u origin <branch-name>` then `gh pr create`). State the blast radius and restart impact.
4. **Rebase** — Before merging or updating the PR, rebase it on top of `main` and force-push (`git fetch origin && git rebase origin/main`, then `git push --force-with-lease`).
5. **Merge (deploy)** — Merging into `main` is the deployment trigger. Small change → merge directly; **big change → wait for the user's approval**. **Always use a rebase merge** (`gh pr merge <pr> --rebase`); if the base branch policy blocks it, add `--admin`.
6. **Reconcile** — When needed, force the sync instead of waiting for the interval (`flux reconcile source git flux-system -n flux-system`, then `flux reconcile kustomization <name> -n flux-system` / `flux reconcile helmrelease <name> -n <ns>`), and check it goes Ready (`flux get kustomizations -A`) on every affected cluster.
7. **Cleanup** — After the merge, delete the feature branch both remotely and locally (`git push origin --delete <branch-name>` if not auto-deleted, then `git branch -d <branch-name>`) and switch back to `main` (`git checkout main && git pull --ff-only`).

**Big change** (wait for approval before merging): anything that restarts or
evicts stateful/critical pieces (Ceph, OVN/OVS, Galera, rabbitmq, nova-compute
— incl. `novaComputeConfig`/`setup.ovn.controller.*` edits, which evict VMs —
etcd/Kamaji, Vault, Cilium, Prometheus/Mimir), touches several components or
clusters at once, bumps CRDs/major charts, rotates ClusterClass templates,
deletes resources or changes `prune`, or has an unclear rollback. When unsure,
treat it as big.

**Rules:**

- Never amend commits or force-push `main`.
- Never commit secrets — everything sensitive flows through Vault/ESO.

## Project Overview

**Argus** is RPCU's GitOps repo for Kubernetes cluster config, built with Flux
CD. Almost the entire stack is declarative and reconciled by Flux to match
`main`: the clusters (mgmt + openstack), Cilium CNI, Rook/Ceph storage, the full
OpenStack control plane (Yaook operators + service CRs), Neutron/OVN networking,
cert-manager/trust-manager, Gateway API/kgateway, ExternalDNS/Designate, Cluster
API/CAPO lifecycle, and OpenStack tenant resources via Crossplane. No click-ops.

**Adding a compute node is trivial:** don't edit this repo — join the node to the
openstack cluster and apply the right node labels. Yaook operators watch labels
and schedule the OpenStack agents (nova-compute from `nova.yaml`, ovn-controller
from `neutron.yaml`), register the hypervisor, and wire OVN. Node selection:
`compute.configTemplates[].nodeSelectors[].matchLabels` (`infrastructure/yaook/nova.yaml:24`) and
`setup.ovn.controller.configTemplates[].nodeSelectors[].matchLabels` (`infrastructure/yaook/neutron.yaml:94`).
Current `matchLabels: {}` = match-all.

---

## 1. Directory Structure

### Root

- `clusters/` cluster configs · `infrastructure/` reusable components ·
  `nix/` custom Nix packages · `npins/` pinned deps (`npins update`) ·
  `devenv.nix`/`devenv.yaml`/`devenv.lock` · `.envrc` · `renovate.json5`
  (see Section 5).
- `nix/sveltosctl.nix` — Sveltos CLI (v1.9.0).

### clusters/openstack/ (baremetal primary cluster)

Master `kustomization.yaml` plus per-concern Flux Kustomizations:
`cilium`, `cert-manager`, `cert-manager-issuer`, `trust-manager` (setup→configs),
`gateway-api`, `kgateway-crds`→`kgateway`, `external-secrets`, `flux-operator`,
`fluxcd/`, `yaook-operator`, `smartctl-exporter`, `openstack-exporter` (dependsOn external-secrets +
monitoring, `wait: false`).

- `yaook-rabbitmq-probes.yaml` — raw `MutatingAdmissionPolicy` + binding (cluster-scoped,
  so it lives here, not under the `namespace: yaook` kustomization). On pod CREATE
  it swaps yaook's `rabbitmq-diagnostics` exec probes (4 Erlang CLI boots/30s,
  ~1.8 CPU-s each ≈ 0.25–0.5 core per idle broker) for liveness `httpGet /` on
  `managements` (HTTPS) and readiness `tcpSocket` on `amqps`. Startup probe is
  untouched. `failurePolicy: Ignore`; only fires while yaook still ships exec
  probes. Running brokers keep the old probes until they restart.
- `rook.yaml` — three Kustomizations: `rook-setup` → `rook-ceph-csi`
  (`./infrastructure/rook/csi-drivers`) → `rook-configs`.
- `crossplane.yaml` — `crossplane` (Helm) → `crossplane-openstack` →
  `crossplane-zitadel` → `crossplane-compositions` → `crossplane-resources`
  (overlay `./clusters/openstack/crossplane`, `prune: false`).
- `crossplane/` — **openstack overlay** (concrete instances). `activation-policy.yaml`:
  the `default` MRAP (only the managed resource kinds in use). `openstack/`:
  OpenStack managed/composite resources (networks, routers, flavors, groups,
  projects, security groups, DNS zone) + `ClusterProviderConfig` (ns yaook).
  `zitadel/`: the SINGLE-owner shared Zitadel platform (org `rpcu`, projects,
  roles, actions, GitHub IdP, IdP-only login policy) + `ProviderConfig` + the `openstack`/`netbird`/`kubernetes`
  OIDC apps (ns zitadel). The `kubernetes` app is a public/native PKCE client
  with **no client secret**, used by CAPI clusters' apiserver OIDC.
  **`email_verified` is meaningful** (2026-12-31): the GitHub IdP lists the
  `user:email` scope, so Zitadel takes the verified primary email even when it
  is private (without it, Zitadel asked users to type one); the
  `setEmailVerified` action is a no-op (kept as an object: prune is false and
  it is bound to the Pre Creation trigger). Someone without a verified GitHub
  email confirms the address they type with Zitadel's code. atlas' Ente code
  page (`photos-code.rpcu.io`) gives sign-up codes to verified emails only:
  never bring back an action that sets emails verified.
  **The mgmt cluster must NOT manage the Zitadel platform — both clusters share
  one Zitadel instance.**

### clusters/mgmt/ (CAPI management cluster)

Bootstrapped with kind + `clusterctl`; intended to self-manage after
`clusterctl move`. Master `kustomization.yaml` plus:

- `cilium.yaml` — shared base + mgmt patches (k8sServiceHost 172.16.255.212:6443,
  base `socketLB.hostNamespaceOnly: false`). **Cilium LB disabled on mgmt**:
  `l2announcements.enabled: false` + `$patch: delete` of `CiliumLoadBalancerIPPool`
  and `CiliumL2AnnouncementPolicy`. LoadBalancer is served by the OpenStack CCM
  via Octavia.
- `cert-manager.yaml`, `gateway-api.yaml`, `kgateway-crds.yaml`.
- `kgateway.yaml` — patched for mgmt: JSON-6902 removes the Cilium
  `lbipam.cilium.io/ips` annotation; listener hostnames → `*.mgmt.rpcu.lan`;
  cluster-issuer → `root-mgmt`; certificateRefs → `rpcu-lan-wildcard-tls`.
- `cert-manager-issuer.yaml` — mgmt-local chain (independent of openstack's
  `root-rpcu`): `selfsigned` → `root-mgmt` CA (ns cert-manager, isCA, RSA-4096,
  87600h) → `root-mgmt` ClusterIssuer; leaf `rpcu-lan-wildcard-tls`
  (ns kgateway-system, `*.mgmt.rpcu.lan`). `root-mgmt` can sign any `.rpcu.lan`.
- `external-secrets.yaml`, `cluster-api-operator.yaml`, `cluster-api-providers.yaml`.
- `capi-janitor.yaml` — `./infrastructure/capi-janitor` (`dependsOn:
cluster-api-providers`). The capi-janitor-openstack operator; purges dangling
  OpenStack resources (FIPs, Octavia LBs, SGs, Cinder volumes+snapshots, appcred)
  left by OCCM/Cinder-CSI when an `OpenStackCluster` is deleted (finalizer
  `janitor.capi.stackhpc.com`), BEFORE CAPO tears down the network (avoids the
  OCCM-LB-holds-network deadlock).
- `openstack-ccm-identity.yaml` / `openstack-ccm.yaml` — ESO cloud-config +
  OCCM HelmRelease (LoadBalancer via Octavia + Node init).
- `external-snapshotter-crds.yaml` / `external-snapshotter.yaml` (v8.6.0).
- `openstack-cinder-csi.yaml` — Cinder CSI (StorageClass for Cinder PVCs).
- `ceph-csi-cephfs.yaml` + `ceph-csi-cephfs/` overlay — RWX `ceph-cephfs`
  StorageClass backed by openstack `rpcu-fs`; `wait: false` (needs mgmt Vault
  path `secrets-mgmt/ceph-csi`). NOTE: RWX is now served via `csi-driver-nfs`
  (see below); this external ceph-csi path is retained per overlay.
- `external-dns.yaml` — InternalDNS/Designate; `wait: false`.
- `crossplane.yaml`, `crossplane-zitadel.yaml` (provider only).
- `crossplane-resources.yaml` — **mgmt overlay** `./clusters/mgmt/crossplane/zitadel`
  (`prune: false`): mgmt's own Zitadel `ProviderConfig` + the **chihiro** `Oidc`
  app. References the shared org/project by **literal external ID** (org rpcu
  `369994019545117645`, project administration `370001231734928333`) since those
  MRs are owned by openstack. Writes `chihiro-oidc-conn`
  (`attribute.client_id`/`client_secret`) into chihiro-system. Also the
  **grafana** app (`grafana-oidc-conn` → monitoring) and the **vault** app
  (`oidc-vault.yaml`, `vault-oidc-conn` → ns vault; role assertion on, redirects
  `https://vault.mgmt.rpcu.lan/ui/vault/auth/oidc/oidc/callback` + the CLI's
  `http://localhost:8250/oidc/callback`, hence `devMode: true`) for Vault's OIDC login.
  The Vault side is `clusters/mgmt/crossplane/vault/oidc.yaml` (provider-vault):
  jwt `AuthBackend` `oidc` (Zitadel discovery, client_id `405103611606083868` copied in
  plain text since the CRD takes no secret ref for it, secret from `vault-oidc-conn`,
  listed on the UI login page, 8h/12h TTL), `AuthBackendRole` `rpcu-admin` (bound
  claim `groups: rpcu-admin`, user claim `email`) and Policy `oidc-admin` (full admin).
  Root token and AppRoles are unaffected; rollback = delete the three objects.
- `chihiro.yaml`, third Kustomization `chihiro-cluster-ca` — namespace holding
  each cluster's PUBLIC CA as ConfigMap `<namespace>.<name>`, filled by the
  Sveltos profile `chihiro-cluster-ca`. Chihiro gets its CAs there and must have
  no access to Secrets (the `<cluster>-ca` ones also hold the private key).
- `chihiro.yaml`, second Kustomization `chihiro-terminal`
  (`./clusters/mgmt/apps/chihiro-terminal`) — where chihiro's browser terminals
  run, for both instances: `restricted` namespace, quota (10 pods),
  NetworkPolicy (DNS, `172.16.255.0/24:6443` and mgmt's Kamaji API servers only), and a Role letting
  chihiro start/exec/delete pods there only. A cluster whose API is outside
  that range needs a rule. The binding names OpenChoreo's generated
  ServiceAccount.
- `chihiro.yaml` — chihiro's **argus-owned support objects**
  (`./clusters/mgmt/apps/chihiro`); **chihiro itself is deployed by hestia /
  OpenChoreo**: env `production` on mgmt
  (`chihiro.mgmt.rpcu.lan`) and env `public` on the production cluster
  (`chihiro.rpcu.io`). Its form config (`cluster.template` with the
  `sveltos.argus.rpcu.io/*` labels and `capo-version` annotation) now lives in
  hestia's `openchoreo/namespaces/rpcu/projects/testing/chihiro.yaml`. What stays
  here: the `chihiro-system` namespace (target of the Crossplane Zitadel Oidc
  connection secret), `oidc.yaml` ESO remap `chihiro-oidc-conn` → `chihiro-oidc`
  (`clientId`/`clientSecret`), the generated session key, the
  `chihiro-viewer-role` ClusterRole (bound to the public instance's
  `chihiro-external` SA; read only, on purpose: chihiro changes clusters with the
  signed-in user's token), and the **Vault push** (`vault-push.yaml`):
  ExternalSecret `chihiro-vault-bundle` gathers `clientId`/`clientSecret`/
  `session_key` + a kubeconfig for `chihiro-external` (`external-sa.yaml`,
  server `https://172.16.255.212:6443`); PushSecrets write them to
  `secrets-mgmt/chihiro` (env production) and `secrets-production/chihiro`
  (+ kubeconfig, env public). Vault access: Crossplane `Policy`/`AuthBackendRole`
  `chihiro-push` (`clusters/mgmt/crossplane/vault/chihiro-push.yaml`, role on
  a Crossplane-managed `clusters/mgmt` Kubernetes auth mount — Crossplane gets
  403 on the hand-made `kubernetes` mount — SA `chihiro-system/chihiro-vault-push`,
  write only on those two paths).
- `dragonfly-operator.yaml` — Dragonfly (Redis-compatible) for chihiro sessions.
- `trust-manager.yaml` — trust-manager on mgmt: `trust-manager-setup` (shared
  `./infrastructure/trust-manager/setup` base, dependsOn cert-manager) +
  `trust-manager-configs` (`./clusters/mgmt/trust-manager`: Bundle
  `rpcu-ca-trust` from the `root-mgmt` + `rpcu-ca-public` Secrets' `ca.crt` in
  cert-manager → ConfigMap/Secret `rpcu-ca-trust` in every namespace, same as
  workload clusters).
- `openchoreo-data-plane.yaml` — OpenChoreo data-plane agent on mgmt
  (`./clusters/mgmt/apps/openchoreo-data-plane`, planeID `mgmt` via postBuild
  `OPENCHOREO_PLANE_ID`), dependsOn cert-manager-issuer. Reuses the
  `infrastructure/openchoreo-data-plane` base and adds the **shared agent CA**
  (`agent-ca.yaml`: 10y ECDSA Certificate `openchoreo-agent-ca` from the
  `selfsigned` ClusterIssuer); its server CA `rpcu-ca-trust` comes from mgmt's
  trust-manager (dependsOn `trust-manager-configs`). Every DataPlane CR in hestia
  trusts that CA as `clientCA`; re-keying it means updating all of them.
- `vault.yaml` — `./infrastructure/vault`, dependsOn kgateway +
  openstack-cinder-csi. HA Vault (3-node Raft, no Consul); chart Ingress off,
  HTTPRoute at `vault.mgmt.rpcu.lan`; PVCs request `cinder-delete`. 3 replicas
  need 3 nodes (required podAntiAffinity).
- `kubernetes-rbac.yaml` — bare Group RBAC (`kube-admin`→`cluster-admin`;
  `kube-user` deliberately has no access on mgmt), matching the Zitadel `groupsClaim` bare names + empty
  ClusterClass `groupsPrefix`. Harmless before OIDC.
- `sveltos.yaml` — `./infrastructure/sveltos`, `prune: true`.
- `monitoring.yaml` — kube-prometheus-stack (patched: Mimir remote_write
  `http://mimir-gateway.monitoring.svc:80/api/v1/push`, `externalLabels.cluster: mgmt`).
- `mimir.yaml` (dependsOn monitoring), `grafana-operator.yaml`, `grafana.yaml`
  (dependsOn monitoring+mimir+grafana-operator, `grafana.mgmt.rpcu.lan`).
- `grafana-alerting.yaml` — split from grafana for blast-radius isolation
  (`wait: false`; its Discord ExternalSecret needs Vault `secrets-mgmt/grafana`).

> **mgmt Crossplane/chihiro OIDC.** The `crossplane-provider-zitadel` admin secret
> (ns zitadel) is created **manually** on mgmt. mgmt must NOT manage the shared
> Zitadel platform — that's owned by the openstack overlay.

### Workload clusters (no `clusters/` dir — fully Sveltos-driven)

The `flux` ClusterProfile bootstraps Flux Operator + a FluxInstance syncing
directly to `./infrastructure/fluxcd/operator` (self-reconciling). Everything
else is pushed per-cluster by labelled Sveltos ClusterProfiles (see
`infrastructure/sveltos`). No shared Git sync path forces an addon onto every
cluster — opt-in addons live in their own labelled ClusterProfiles.

### infrastructure/ — Reusable Components

Each component below is a directory with the usual `helmrepo.yaml` /
`helmrelease.yaml` / `namespace.yaml` / `values.yaml` / `kustomization.yaml`
unless noted. Only non-obvious specifics are listed.

- **cert-manager/** (v1.19.2) — `values.yaml`: `prometheus.enabled: true`
  (exposes the metrics Service/endpoint) + `prometheus.servicemonitor.enabled:
FALSE` **unconditionally**. The cert-manager base NEVER emits a ServiceMonitor
  (this shared base reaches mgmt, openstack AND opt-in workload clusters, many
  WITHOUT kube-prometheus-stack, so a chart-rendered SM would hard-fail the
  HelmRelease on `no matches for kind "ServiceMonitor"`). The cert-manager
  ServiceMonitor is instead **owned by the monitoring add-on**
  (`infrastructure/monitoring/cert-manager-servicemonitor.yaml`) — the component
  that ships the ServiceMonitor CRD, so it can never race itself. Do NOT re-enable
  the chart SM via per-cluster HelmRelease patches; that reintroduced a
  monitoring↔cert-manager CRD deadlock (see §8 "monitoring-gated ServiceMonitors").
- **openchoreo-data-plane/** (chart `openchoreo-data-plane` 1.2.2,
  `oci://ghcr.io/openchoreo/helm-charts`) — OpenChoreo cluster agent dialing
  `wss://cluster-gateway.platform.rpcu.lan/ws` (hestia's control plane).
  Needs `${OPENCHOREO_PLANE_ID}` (Flux postBuild). `generateCerts: false` +
  `caSecretName: openchoreo-agent-ca`: with generateCerts each 90-day renewal
  mints a new self-signed cert that no longer matches the DataPlane CR's
  clientCA. Chart Gateway (and its TLS listener validation) disabled: DataPlanes
  route through the cluster's `kgateway-system/https`. `agent-extra-rbac.yaml`
  grants the agent SA kinds the chart role lacks (`dragonflydb.io/dragonflies`
  for hestia's `dragonfly` trait) — extend it when a hestia trait renders a new
  CRD kind. Server trust:
  `rpcu-ca-trust` (cluster-gateway chains pki-int.mgmt → root-mgmt). Consumed by
  mgmt directly and by the `openchoreo-data-plane` Sveltos profile (label
  `sveltos.argus.rpcu.io/openchoreo-data-plane: enabled`, dependsOn
  flux-instance + trust-manager, so also needs the cert-manager label), which
  copies the CA Secret from mgmt via templateResourceRefs. Enabled on
  `production` by label; chihiro has an `openchoreoDataPlane` toggle. The
  `openchoreo-control-plane` profile (label on `platform`) copies only the CA's
  public `ca.crt` to Secret `rpcu/openchoreo-agent-ca` on platform, which every
  hestia DataPlane CR uses as `clientCA.secretKeyRef`.
- **trust-manager/** (v0.18.0) — `setup/` (chart) + `configs/bundle.yaml` (openstack `rpcu-bundle`: old `root-rpcu` + `rpcu-vpn-ca` + the OpenStack-internal CA inline; kgateway's BackendTLSPolicies to the yaook APIs read it). See "RPCU CAs" in §8.
- **cilium/** (v1.18.6) — `ciliumloadbalancerippool.yaml` (10.0.0.240-253),
  `ciliuml2announcementpolicy.yaml`, `values.yaml`.
- **gateway-api/** (v1.4.1) — remote experimental CRDs.
- **kgateway/** (v2.2.2) — `crds/` (ns kgateway-system, OCI repo), `helmrelease.yaml`,
  `gateway.yaml` (openstack), `listenerpolicy.yaml` (`ListenerPolicy` `upgrades`: WS upgrades, 1h idle timeout, JSON access logs under `spec.default.httpSettings`; replaced `HTTPListenerPolicy`, which kgateway 2.5 removes).
  `helmrelease.yaml` sets top-level `resources` (192Mi/384Mi/20m).
- **monitoring/** (kube-prometheus-stack v97.3.1) — Grafana disabled, 6h local
  retention, 5Gi PVC. Per-cluster `remoteWrite`/`externalLabels` via Flux patches.
  **Cardinality control lives here**, split per kubelet endpoint
  (`metricRelabelings`/`cAdvisorMetricRelabelings`/`probesMetricRelabelings` —
  a rule in the wrong list silently never fires, §8). Drops high-cardinality
  apiserver/etcd histograms and disables dependent rule groups
  (`kubeApiserver{Burnrate,Histogram,Slos}`, `k8sContainerMemory{Cache,Swap}`).
  KSM `customResourceState` for Flux CRDs (`gotk_resource_info`); Flux CRD RBAC
  lives under `kube-state-metrics.rbac.extraRules` (top-level), NOT the nested
  `customResourceState.rbac`. KSM resources under the hyphenated
  `kube-state-metrics:` key (192Mi/384Mi/25m), not `kubeStateMetrics.resources`.
  **Owns the cert-manager ServiceMonitor** (`cert-manager-servicemonitor.yaml`, a
  standalone SM in ns `monitoring`, label `release: kube-prometheus-stack`,
  `namespaceSelector: [cert-manager]`) — this add-on ships the ServiceMonitor CRD,
  so it can never race itself. The cert-manager chart SM is OFF everywhere (§8
  "monitoring-gated ServiceMonitors"). `kube-prometheus-stack` installs the CRD
  via `install/upgrade.crds: CreateReplace` and does NOT use cert-manager for its
  admission webhooks, so the monitoring add-on has NO dependency on cert-manager
  (the `monitoring` Sveltos profile must NOT `dependsOn: cert-manager` — that
  deadlocked clusters opting into both, §8).
- **smartctl-exporter/** (chart 0.20.1, openstack only): SMART health of the
  hypervisors' disks, alerts in `grafana/alerting/rules-disk-health.yaml`.
  Alerts on defects only (media errors, spare blocks, critical warnings), never
  on wear: Hetzner doesn't replace a disk for wear alone.
- **openstack-exporter/** (image v1.6.0, openstack only) — **plain manifests**
  (upstream chart isn't published). Emits the ONLY `openstack_*` family. ESO
  `SecretStore` reads `keystone-admin` (ns yaook) → `clouds.yaml`
  (`auth_url: https://keystone.yaook.svc:5000/v3` internal, `verify: false`,
  `region_name: hetzner`, `identity_interface: internal`). Deployment
  (`--endpoint-type internal`, distroless — scrape via pod IP) + Service 9180 +
  ServiceMonitor 60s (label `release: kube-prometheus-stack`, scraped by both
  selectors). Does NOT expose hypervisor-capacity nova metrics (absent on this
  cloud); VM counts via `openstack_nova_total_vms` (=11) /
  `openstack_nova_limits_instances_used`; per-VM state via
  `openstack_nova_server_status` (4=ERROR, 0=ACTIVE, 11=SHUTOFF).
- **mimir/** (chart v6.2.4) — `mimir-distributed`, 1 replica/component, **S3
  (Ceph RGW) block storage**, 72h retention. `httproute.yaml`
  `mimir.mgmt.rpcu.lan`. Ruler/alertmanager/Kafka-ingest disabled. **Storage MUST
  be S3, not filesystem** (§8 "Mimir storage"): the chart runs
  ingester/compactor/store-gateway as separate pods each with its OWN PVC, so
  `backend: filesystem` gives the ingester a private "bucket" the compactor can't
  see → compactor `users=0`, never compacts, never applies retention → ingester
  PVC grows unbounded (and long-term queries return nothing). `common.storage`
  points at `s3.rpcu.vpn` (bucket `mimir`, the OBC in
  `infrastructure/rook/configs/mimir-bucket.yaml` on openstack); creds via the
  `mimir-s3` ExternalSecret (`externalsecret.yaml`, Vault `secrets-mgmt/mimir`)
  injected with `global.extraEnvFrom` + Mimir `-config.expand-env`. TLS:
  `insecure: false` + `http.insecure_skip_verify: true` (HTTPS to the gateway,
  skip verify — mgmt has no trust bundle); `bucket_lookup_type: path` +
  `dualstack_enabled: false` for Ceph. Ingester PVC 10Gi (head+WAL only),
  store-gateway 5Gi (index-headers); the compactor's scratch space is an
  emptyDir on the node's local disk, capped by a 20Gi `ephemeral-storage` limit
  (§8 "Mimir compactor scratch"). Set
  ONLY `common.storage` (blocks*storage inherits). Bootstrap: seed Vault +
  `mimir` policy first (`infrastructure/vault/README.md`), else pods crash on the
  missing `${AWS*\*}` env.
- **grafana-operator/** (v5.16.0) — watches all namespaces (DaaS).
- **grafana/** (Operator CRDs v1beta1) — `grafana.yaml` (5Gi PVC, label
  `dashboards: grafana-central`, Zitadel OIDC `grafana-oidc-conn`),
  `mimir-datasource.yaml`, `httproute.yaml` `grafana.mgmt.rpcu.lan`, and
  `dashboards/`: cluster-overview, pvc-storage, node-filesystem,
  ceph-storage (rewritten vs real `ceph_*` names, 20 panels),
  openstack-control-plane (**openstack-only**, pinned `cluster="openstack"`, no
  `$cluster`; only `$node`; every metric verified against the live exporter —
  NO `openstack_*` or latency-histogram panels), palworld (hand-built vs
  Banh-Canh/palworld-exporter-go from the atlas repo, 37 panels, `$cluster`),
  fluxcd (`gotk_resource_info` + `gotk_reconcile_duration_seconds_*`, 17 panels),
  cert-manager (`certmanager_certificate_expiration_timestamp_seconds` +
  `_ready_status`, `$cluster`+`$namespace`).
- **grafana/alerting/** — **own Flux Kustomization** (ns monitoring). Grafana-
  managed alert rules (Mimir ruler + local Alertmanager are both off, so
  Grafana unified alerting is the ONLY delivery path). ONE rule set covers every
  cluster remote_writing to Mimir (`cluster` external label auto-appears).
  - `discord-secret.yaml` ESO (`secrets-mgmt/grafana` → `discord-webhook-url`
    via `vault-backend` ClusterSecretStore; ESO adds the KV-v2 `/data/` itself).
  - `folder.yaml` `GrafanaFolder Alerts` (needed — AlertRuleGroup requires a real
    folderRef, unlike dashboards).
  - `contactpoint-discord.yaml` (`receivers[]` form, needs operator ≥5.21.0;
    mgmt runs 5.24.0; URL injected via `valuesFrom`→`targetPath: url`).
  - `notification-policy.yaml` (single global tree; root `discord`; grouped by
    folder/alertname/cluster; critical re-notify hourly; `NodeCPUHigh` routed
    first with `mute_time_intervals: [always]` — still evaluated and visible in
    Grafana, never sent to Discord).
  - `mutetiming-always.yaml` — `GrafanaMuteTiming` `always` (00:00–24:00 every
    day) for informational alerts that shouldn't notify.
  - `rules-node.yaml` (interval 1m): `NodeCPUHigh` (>85%, **1h**), `NodeMemoryHigh`
    (>90% MemAvailable, **1h**), `NodeDiskSpaceLow` (>85%, 15m), `NodeNotReady`
    (critical, 10m).
  - `rules-storage.yaml` (5m): `PersistentVolumeSpaceLow` (>85%, 15m).
  - `rules-pods.yaml` (1m): `PodCrashLoopBackOff`, `PodRestartingFrequently`
    (>3/15m), `PodContainerNotReady` (15m, excl. Jobs + Waiting).
  - `rules-openstack.yaml` (5m, all `cluster="openstack"`): `NovaVMInError`
    (server_status==4), `OpenStackServiceDown` (<8 of 8 up), `NovaComputeAgentDown`,
    `OctaviaLoadBalancerNotOnline`.
  - `rules-flux.yaml` (1m): `FluxReconciliationErrors`, `FluxReconciliationTimeouts`,
    `FluxControllerHighErrorRate`, `FluxResourceStale`, `FluxResourceNotReady`
    (`gotk_resource_info{ready="False"}`). **MUST NOT use `$cluster`** (§8).
  - `rules-certmanager.yaml` (5m): expiry Critical (<10% lifetime) / Warning
    (<20% lifetime, percentage-of-lifetime via `label_join`, not fixed days) +
    NotReady (15m). Needs cert-manager metrics + ServiceMonitor sub-toggle.
  - `rules-backups.yaml` (5m; off-site backups defined in atlas
    `infrastructure/backups`): `BackupVolumeFailing` (a `volsync-src-*` Job still
    there after 2h; VolSync deletes it on success), `BackupVolumeMissed`
    (`volsync_volume_out_of_sync`, 3h), `BackupDatabaseMissed` (last good
    `postgres-backup` or `vault-backup` >27h old), `BackupControllerDown` (no VolSync metrics, 1h).

  Non-obvious rule facts (verified live, do NOT "simplify"):
  - Rule shape is 3 stages: `A` instant PromQL → `B` reduce(last) → `C` threshold
    (`condition: C`).
  - `NodeDiskSpaceLow` MUST keep `and on (cluster,instance,mountpoint)
(node_filesystem_readonly == 0)` — NixOS `/nix/store` is RO + ~100% full.
  - `NodeNotReady` must NOT use `== 0` (that → NoData when healthy); query raw
    `kube_node_status_condition{...,status="true"}` and threshold `lt 1`.
  - `noDataState: OK` is deliberate (a broken Mimir must not fire everything).
  - Panel linking uses `annotations.__dashboardUid__` + `__panelId__` (both
    required; `__panelId__` a quoted string); the CRD `rules[].dashboardUid/panelId`
    fields are deprecated/ignored.

  Manual prereq (`infrastructure/vault/README.md`): a `grafana` Vault policy must
  be attached **alongside** `crossplane` on the `external-secrets` role and the
  webhook seeded at `secrets-mgmt/grafana`, or notifications don't deliver.

- **rook/** (Ceph v21.2.2):
  - `setup/helmrelease.yaml` — rook-ceph chart v1.20.1 (`crds.enabled: true`
    only; since v1.20 the operator no longer deploys CSI drivers — see csi-drivers).
  - `csi-drivers/helmrelease.yaml` — `ceph-csi-drivers` v1.0.3 (targetNamespace
    rook-ceph): `imageSet.name: rook-csi-operator-image-set-configmap`, Driver CRs
    `rook-ceph.{rbd,cephfs}.csi.ceph.com` (KEEP the `rook-ceph.` prefix to match
    existing provisioners); nfs/nvmeof disabled. Do NOT also set CSI values in the
    operator chart.
  - `configs/cephcluster.yaml` — 3 mons (lucy, makise, quinn).
    `monitoring.enabled: true` (creates the `rook-ceph-mgr` ServiceMonitor →
    `ceph_*`; without it Mimir has zero ceph metrics). priorityClassNames
    (mon/osd `system-node-critical`, mgr `system-cluster-critical`); resources
    for mon/mgr/osd — **osd cpu request 300m** (NOT 2; 72h p95 ~260m, max
    ~325m; over-reservation wedged OVN on quinn — §8), **4Gi memory limit is
    load-bearing**: live `osd_memory_target` = 0.8 × the LIMIT (not the
    request), so don't shrink it; no CPU limit.
  - `configs/cephblockpool.yaml` — RBD replica-2 nvme, `pg_autoscale_mode: on`
    - `target_size_ratio: 0.8`. ALL pools must use nvme-classed CRUSH rules (§8).
  - `configs/cephfilesystem.yaml` — `rpcu-fs` (replica-2 metadata + `data0` on
    nvme, MDS activeCount 1 + standby-replay, `preserveFilesystemOnDelete: true`).
    Provides RWX-capable POSIX FS. MDS `system-cluster-critical`, 2Gi/4Gi,
    **required podAntiAffinity** on hostname. `data0` also `pg_autoscale_mode: on`
    - `target_size_ratio: 0.8` (§8 OSD-full incident).
  - `configs/cephobjectstore.yaml` — S3, both pools `deviceClass: nvme`.
  - `configs/storageclassrdb.yaml` (`general`, default, RWO),
    `storageclasscephfs.yaml` (`cephfs`, RWX, not default, in-cluster only).
  - `configs/cephnfs.yaml` — `CephNFS rpcu-nfs` (1 Ganesha) + LoadBalancer pinned
    `10.0.0.245` (via `lbipam.cilium.io/ips` annotation, NOT `spec.loadBalancerIP`)
    on TCP/2049. Exists because Rook is pod-networked (mons/MDS/OSDs advertise
    pod/ClusterIPs unreachable externally). `server`: `system-cluster-critical`,
    500m/1Gi/2Gi (no CPU limit), relaxed livenessProbe (failureThreshold 24,
    periodSeconds 15 ≈ 6min). **`security_label: false` remount trap**: after any
    change, restart ganesha AND force-remount every consuming cluster (statx()
    EREMOTEIO otherwise on Linux 6.x+).
  - `configs/nfs-export-ensure.yaml` — hourly CronJob enforcing the `rpcu-nfs`
    export (mgr `nfs` state, not CR-declarable) + `security_label: false`.
    Also creates `/single`, whose files go to pool `rpcu-fs-single`.
  - **Single-copy data** (`rpcu-fs-single`, StorageClass `ceph-cephfs-single`,
    owner decision 2026-12-25): for media only. Losing one OSD loses nearly every
    file; a host that is down blocks reads. **Before replacing an OSD's disk,
    `ceph osd out` it and wait until it is empty.** To move an existing PVC
    without changing it: set `ceph.dir.layout.pool` on its folder (new files
    follow), then run `infrastructure/rook/move-pool.py <folder> <pool>` in the
    toolbox (rewrites the old files, keeps hard links, can be stopped and rerun).
  - `configs/openstack-clients.yaml` — CephClients `glance` + `cinder`.
  - `configs/rook-ceph-config.yaml` — `mon_max_pg_per_osd = 400`.
  - `configs/toolbox-deployment.yaml`, `configs/gateway/httproute-ceph.yaml`.
- **csi-driver-nfs/** (chart v4.13.4) — RWX over NFS for clusters with no local
  Ceph (mgmt + workload VMs). REPLACES external ceph-csi-cephfs (which couldn't
  work: pod-networked Rook). `storageclass.yaml` RWX `ceph-cephfs`
  (`provisioner: nfs.csi.k8s.io`, `server: 10.0.0.245`, `share: /rpcu-fs`,
  `nfsvers=4.1` — keep `server` in sync with the CephNFS LB IP). No secrets;
  only TCP/2049. Consumers: `clusters/mgmt/csi-driver-nfs.yaml` + Sveltos
  `csi-driver-nfs` ClusterProfile. **`security_label: false`** on the export is
  mandatory (statx() EREMOTEIO on Linux 6.x+ breaks Radarr/Jellyfin, etc.).
- **crossplane/** (v2.2.0) — beta features (usages, realtime-compositions).
  Shared bases hold cluster-agnostic pieces only; concrete instances live in
  per-cluster overlays (there is ONE shared Zitadel instance).
- **crossplane-openstack/** — provider-openstack (cluster-scoped).
- **crossplane-zitadel/** — provider-zitadel (provider only; ProviderConfig +
  platform + OIDC apps are per-cluster overlays).
- **crossplane-compositions/** — XRD `externalnetworks.networking.rpcu.io` +
  Composition `external-network` (Network+Subnet+RouterV2) + patch-and-transform
  Function. Kept as its own Kustomization to avoid pruning the in-use XRD.
- **external-secrets/** (v2.3.0).
- **kyverno/** (chart v3.9.1 / app v1.19.1) — Kyverno + the **OIDC guardrails**
  for workload clusters (Sveltos `kyverno` add-on; clusters with both
  `.../oidc-rbac` and `.../kyverno` enabled — chihiro sets `.../kyverno` on every
  cluster it creates). Base = HelmRepository/HelmRelease/
  namespace (`kyverno` ns, single-replica controllers, webhook scope at chart
  defaults). `policies/` (own Flux Kustomization pushed second, `dependsOn:
kyverno`) — CEL policies (`policies.kyverno.io/v1`; `ClusterPolicy` is removed
  in 1.20), all with the same two `matchConditions` evaluated by the API server
  before anything runs: **username is a Zitadel user** —
  `https://rpcu-gabeck.eu1.zitadel.cloud#<id>` (claim `sub`; an empty username
  prefix counts as unset, so the API server prepends `<issuer>#` — verified
  with `kubectl auth whoami`) or a bare numeric id — and not
  `system:masters`/`kubeadm:cluster-admins`. So only OIDC humans are
  ever evaluated — the `kubernetes-admin` cert CAPI/Sveltos push with (group
  `kubeadm:cluster-admins`, NOT system:masters), SAs, nodes are never matched.
  Six `ValidatingPolicy`s set `autogen.validatingAdmissionPolicy` → native VAPs
  (no webhook, failurePolicy Fail, can't wedge the platform):
  `oidc-protect-platform-namespaces` (all writes incl. `*/*` subresources and
  CONNECT — exec/scale/evict/debug/tokens — in kube-system/kube-public/
  kube-node-lease/flux-system/projectsveltos/kyverno + any ns created by a Helm release in one of those (e.g. cilium-secrets) + any ns labelled
  `projectsveltos.io/reason`), `oidc-protect-platform-objects` (Sveltos-labelled,
  Helm releases whose `meta.helm.sh/release-namespace` is a platform ns — e.g.
  Cilium's cluster-scoped objects —, Kyverno-managed, the oidc-cluster-admin
  roles, platform Namespace objects; checks object AND oldObject),
  `oidc-protect-platform-apis` (Sveltos, Kyverno, kro, admissionregistration,
  apiregistration, flowcontrol groups), `oidc-protect-nodes` (incl. CONNECT
  nodes/proxy), `oidc-restrict-serviceaccount-bindings` (no ClusterRoleBinding to
  SAs / `system:*`), `oidc-restrict-privileged-workloads` (PSS-baseline subset on
  Pods incl. ephemeral containers and every workload template: no privileged,
  hostPath, host net/PID/IPC, hostPort, non-baseline caps). Two stay Kyverno
  webhooks: `oidc-protect-addons` (lookup: object's or namespace's Flux
  Kustomization — directly or via its HelmRelease — labelled
  `projectsveltos.io/reason` ⇒ platform add-on; own Flux apps like atlas are
  not; failurePolicy Ignore, OIDC-only) and the GeneratingPolicy
  `oidc-cluster-admin-crd-roles` (one ClusterRole per CRD, label
  `rbac.argus.rpcu.io/aggregate-to-oidc-cluster-admin`, skips Sveltos/Kyverno/kro
  groups (CRDs generated by a kro RGD are in other groups and get one) and CRD names over 63 chars — Kyverno's trigger-name label limit;
  one invalid role fails the whole background batch of 100 CRDs; gpol
  webhooks are always Ignore; `synchronize` off, see below). **Secrets / confused deputies**:
  `oidc-restrict-flux-deputy` (native: OIDC users' Flux Kustomizations/
  HelmReleases must set `serviceAccountName` — Flux controllers are
  cluster-admin with no default SA), `oidc-restrict-external-secrets` (native:
  no ExternalSecret/PushSecret on a ClusterSecretStore/ClusterGenerator, no
  writes to the cluster-scoped ESO kinds — `vault-backend` reads the mgmt
  Vault), `oidc-protect-platform-secret-consumers` (Kyverno webhook,
  failurePolicy **Fail**, OIDC-only: no pod/workload mounting or referencing a
  Sveltos-pushed Secret, no exec/attach/port-forward into one — for shared
  namespaces like default/kamaji-tenants/rpcu), `oidc-tenant-secret-access`
  (GeneratingPolicy: RoleBinding `oidc-cluster-admin:secrets` in every
  namespace that is not platform/add-on and holds no Sveltos Secret; subjects =
  the groups in `kube-system/oidc-access-groups`, which oidc-rbac pushes —
  triggered per Namespace AND on that ConfigMap, then rewriting every eligible
  namespace so chihiro access-group changes propagate) and
  `oidc-revoke-tenant-secret-access` (DeletingPolicy, every 2 min, deletes that
  grant where a Sveltos Secret appears). Both GeneratingPolicies run with **`synchronize: false`**: Kyverno
  v1.19.1's downstream watcher restarts from the generated object's stale
  resourceVersion, hits `410 Expired` forever, burns ~1 core and loses its
  leader lease (46 restarts/3d on production, 98 on platform). Cost: a deleted
  CRD's role and a removed namespace's grant are left behind, and existing
  grants may not be rewritten on an `oidc-access-groups` change. Labelled lookups also filter in CEL
  (the Kyverno CLI's fake client ignores label selectors). `kyverno-rbac.yaml`
  aggregates extra rights to the admission (list Kustomizations/HelmReleases/
  Secrets/Pods), background (clusterroles create/escalate, `bind` on
  oidc-cluster-admin:secrets, rolebindings, list CRDs/namespaces/secrets/CRBs/
  Kustomizations), reports (list CRDs/namespaces) and cleanup (list secrets,
  delete rolebindings) controllers. Admission never protects
  Validating/MutatingAdmissionPolicy objects themselves (API server exemption)
  — RBAC does (oidc-cluster-admin has no write on admissionregistration). Nor
  can admission block READS: Secrets are protected by RBAC alone (no
  cluster-wide Secret access).
- **kro/** (chart 0.11.0, `oci://registry.k8s.io/kro/charts`, ns kro-system) —
  Kube Resource Orchestrator: a `ResourceGraphDefinition` (RGD) defines a new
  CRD and the objects each instance creates. Sveltos `kro` add-on only (label
  `sveltos.argus.rpcu.io/kro: enabled`; production on, for atlas' per-user
  Actual servers). `rbac.mode: aggregation`: kro's ClusterRole `kro:controller`
  only holds what a ClusterRole labelled `rbac.kro.run/aggregate-to-controller:
"true"` adds, so each RGD ships its own role next to it (in the app repo).
  Leader election 60s/50s/10s, `allowCRDDeletion: false` (deleting an RGD
  keeps its CRD and instances), no CPU limit. kro creates objects with its own
  rights, so OIDC users cannot write `kro.run`/`internal.kro.run` (Kyverno
  `oidc-protect-platform-apis`). Not in the `rpcu-platform` priority list: the
  apps it creates keep running without it.
- **descheduler/** (chart v0.36.0, ns descheduler) — kubernetes-sigs
  descheduler as a Deployment (10m interval). Rebalances pods after node churn:
  a worker rollout leaves the first new node holding most pods (mgmt 2026-09-28:
  64 pods / 81% mem requested vs 28 / 44%) and the scheduler never moves them
  back. `LowNodeUtilization` on REQUESTS (memory + pods only; CPU requests are
  p95-sized and uniform) — underutilized <50% mem & <35% pods, overutilized >70%
  mem or >50% pods; control-plane nodes excluded via policy `nodeSelector`;
  PVC-backed pods protected (`PodsWithPVC`); kube-system/flux/sveltos/kamaji/
  tenant-CP (`mgmt`, `kamaji-tenants`)/vault namespaces excluded; max 5
  evictions/node, 2/namespace per cycle, PDBs honoured. Deployed on mgmt
  (`clusters/mgmt/descheduler.yaml`) + opt-in Sveltos `descheduler` profile
  (label `sveltos.argus.rpcu.io/descheduler: enabled`; production on). NOT on
  openstack (single-replica yaook Galera/rabbitmq/OVN — eviction = outage).
- **golinky/** (v0.3.1) — link shortener; `LoadBalancer` pinned `10.0.0.241`.
- **openstack-ccm/** (chart v2.35.0 / app v1.35.0) — LoadBalancer via Octavia +
  Node init (removes the CAPO cloud-provider taint). Replaces Cilium LB on mgmt.
  `values.yaml`: image v1.35.0; `enabledControllers` = cloud-node,
  cloud-node-lifecycle, service (route NOT enabled — Cilium owns pod net);
  `secret.create: false`.
- **openstack-ccm-identity/** — ESO renders `kube-system/cloud-config` from
  `capo-variables` (capo-system). `cloud.conf` `[LoadBalancer]`: `lb-provider=ovn`,
  `lb-method=SOURCE_IP_PORT`, `create-monitor=true` with explicit
  `monitor-delay=10s`/`monitor-timeout=10s`/`monitor-max-retries=3` (OVN defaults
  too aggressive → TLS handshake timeouts, §8). Split out so ESO failure can't
  abort the CCM apply.
- **openstack-cinder-csi/** (chart v2.35.0 / app v1.35.0) — StorageClasses
  `cinder-delete`/`cinder-rwx`. Shares the `cloud-config` secret;
  `secret.name: cloud-config`, `clusterID: "mgmt"`.
  Workload clusters: 60 disks per VM at most (`node-volume-attach-limit` in the shared
  `cloud.conf`, `sveltos/clusterprofiles/openstack-ccm.yaml`), so the scheduler avoids
  full workers. The driver reads it at start: restart its nodeplugin after a change.
  Needs worker images with `hw_disk_bus=scsi` + `hw_scsi_model=virtio-scsi` (hephaestus
  sets them since 2026-12-26; tested with 31 disks). A VM from an older image is full at
  24 and backups or apps get stuck there. mgmt still runs such an image, without a limit.
- **external-snapshotter/** (v8.6.0) — `crds/` + `controller/` remote bases
  (`?ref=v8.6.0`), ns kube-system. Split so CRDs reconcile first.
- **external-dns/** (chart v1.21.1 / app v0.21.0, mgmt only) — inovex Designate
  **webhook** sidecar (in-tree provider removed upstream). Auth via `clouds.yaml`
  (NOT OS\_\* env). `capo-variables` clouds.yaml → `internal-dns/openstack-credentials`.
  **`auth_url` must be the gateway endpoint `https://keystone.rpcu.vpn`.**
  `values.yaml` (mgmt defaults, via `valuesFrom` ConfigMap): `provider.name: webhook`
  (`external-dns-openstack-webhook:2.2.0`), `sources: [ingress, gateway-httproute,
gateway-tlsroute]` + `enableGatewayListenerSets: true` (routes attached to a
  ListenerSet get records too), `policy: upsert-only`, `registry: noop`, `OS_CLOUD=openstack`.
  `secret-credentials.yaml` = ns + SA + capo-system Role/RoleBinding + ESO
  SecretStore/ExternalSecret (mgmt-only). Workload clusters reuse this base;
  the Sveltos profile `$patch: delete`s the 4 mgmt-only resources and appends a
  per-cluster override ConfigMap.
- **sveltos/** (core chart v1.10.0, dashboard v1.10.1, mgmt only) — core
  controllers + RBAC + `clusterprofiles/`. `helmrelease.yaml` per-controller
  `resources` (`addonController.controller` 448Mi/1Gi/80m, etc.; agents +
  driftDetectionManager not tunable in chart 1.12.7). Core values via
  `sveltos-core-values` ConfigMap. `clusterprofiles/kustomization.yaml` labels
  everything `argus.rpcu.io/sveltos-clusterprofile=true` so `capi-management` can
  reuse the base and strip profiles with one labelSelector `$patch: delete`.

  ClusterProfiles (all gated by labels; `type: workload` + a per-addon opt-in
  label unless noted):
  - `oidc-rbac.yaml` — OIDC access for `kube-admin` plus one CRB per name in
    the Cluster's `chihiro.io/groups` annotation (read via
    `templateResourceRefs` `WorkloadCluster`). Label `.../oidc-rbac`. Switched by label in the template: clusters that also have `.../kyverno: enabled` get the
    guarded model — aggregated ClusterRole `oidc-cluster-admin` (base role
    `oidc-cluster-admin:base`: read the built-in groups and every core resource
    except Secrets — subresources listed one by one, RBAC has no `pods/*`;
    write the built-in groups and core minus Secrets/Nodes;
    NO impersonate/escalate/bind/approve/sign, NO write to admissionregistration/
    apiregistration/flowcontrol; CRD access via Kyverno-generated per-CRD roles),
    ClusterRole `oidc-cluster-admin:secrets` (NOT aggregated — bound per
    namespace by Kyverno's `oidc-tenant-secret-access`),
    CRBs `oidc-cluster-admin:kube-admin` / `oidc-cluster-admin:group:<g>`, and
    `driftExclusions` on the aggregated role's `/rules`. Others keep the legacy
    `oidc-kube-admin` / `oidc-group-<g>` → `cluster-admin` bindings (rendered
    byte-identical to before). chihiro sets `.../kyverno: enabled` on every cluster it creates; set it by
    hand on others.
  - `cilium.yaml` — CNI bootstrap via inline templated `helmCharts` (v1.18.6;
    values from the mgmt `Cluster` — apiserver host/port, pod CIDR, domain
    REQUIRED). Label `.../cilium`.
  - `cilium-values.yaml` — Flux takeover: pushes per-cluster values ConfigMap +
    the Flux `cilium` Kustomization CR (path `infrastructure/cilium`), which also
    DISABLES Cilium LB (l2announcements off + `$patch: delete` pool/policy) so it
    doesn't race the OpenStack CCM for LoadBalancer. Label `.../cilium`.
  - `flux.yaml` — TWO profiles: `flux` (`syncMode: OneTime`, `dependsOn: cilium`)
    deploys Flux Operator v0.66.0 via OCI helmChart; `flux-instance`
    (`ContinuousWithDriftDetection`, `dependsOn: flux`) pushes the FluxInstance
    (mirrors `infrastructure/fluxcd/instances/flux.yaml` incl. `--concurrent=2`
    - tmpfs patches; `cluster.domain` per-cluster; sync →
      `./infrastructure/fluxcd/operator`). Spine: cilium → flux → flux-instance →
      (all other addons).
  - `capi-management.yaml` (`dependsOn: flux-instance`, label `.../capi-management`)
    — full CAPI/CAPO stack + Sveltos as Flux Kustomization CRs (Sveltos core,
    ClusterProfiles, cert-manager v1.19.2, external-secrets v2.3.0,
    cluster-api-operator v0.27.0, ORC v2.5.0, CAPI providers, capi-janitor
    (`dependsOn: cluster-api-providers`, mirrors `clusters/mgmt/capi-janitor.yaml`
    — so a promoted mgmt cluster can tear down its own `OpenStackCluster`s without
    the OCCM-LB-holds-network deadlock), capo-identity, ClusterClass templates,
    kamaji `wait: false`). Transfers `capo-variables`
    from mgmt via `templateResourceRefs`. Per-cluster CAPO version override via
    the Cluster annotation `sveltos.argus.rpcu.io/capo-version` (templated patch;
    `"default"`/empty = repo-pinned). RBAC via `capi-management-capo-rbac` +
    `addon-controller-argus-template-reader`. The re-pushed ClusterProfiles
    (`capi-management-sveltos-profiles`) do NOT include oidc-rbac.
  - `vault-auth.yaml` (`dependsOn: flux-instance`, label `.../vault-auth`) —
    per-cluster Vault k8s auth backend (Crossplane provider-vault MRs on mgmt:
    Policy `secrets-<cluster>`, Backend `clusters/<cluster>`, AuthBackendConfig
    from CAPI `<cluster>-ca`, AuthBackendRole) + pushes ESO base + `vault-backend`
    ClusterSecretStore + `root-mgmt` CA bundle to the workload cluster. No static
    tokens. Wired by EventSource/EventTrigger on ESO up. Secret data seeded out
    of band.
  - `cert-manager.yaml` (`dependsOn: flux-instance`, label `.../cert-manager`) —
    per-cluster cert-manager + `vault-issuer` ClusterIssuer from shared mgmt Vault
    PKI intermediate `pki-int` (chained under `root-mgmt`). SUBDOMAIN ISOLATION
    enforced at the Vault PKI Role: `SecretBackendRole cm-<cluster>`
    `allowedDomains: ["<cluster>.rpcu.lan"]` (allowSubdomains/Bare/Wildcard true;
    Glob/AnyName/Localhost/IpSans false). Separate auth mount
    `pki-clusters/<cluster>`. Prereq: `pki-int` bootstrapped + signed by
    `root-mgmt`.
  - `external-dns.yaml` (`dependsOn: flux-instance`, label `.../external-dns`) —
    per-cluster InternalDNS (Flux takeover, no helmChart) with subdomain
    isolation: shared admin-project DNS app-cred (`dns_manager` role only) from
    mgmt `crossplane-system/cloud-controller-app-cred-dns` +
    per-cluster `domainFilters: [<cluster>.rpcu.lan]` + TXT registry
    (`txtOwnerId: <cluster>`, `txtPrefix: edns-`). Reuses the mgmt base with
    `$patch: delete` of the 4 mgmt-only resources.
  - `ceph-csi-cephfs.yaml` (`dependsOn: [flux-instance, vault-auth]`, label
    `.../ceph-csi-cephfs`) — RWX from openstack `rpcu-fs`. Pushes cluster-values
    ConfigMap (remote FSID + mons) + Flux Kustomization; key seeded in Vault
    per cluster out of band.
  - `dragonfly.yaml` (`dependsOn: flux-instance`, label `.../dragonfly`) —
    installs the DragonflyDB operator (Redis-compatible; `dragonflydb.io/v1alpha1
Dragonfly` CRD) via a Flux takeover of the SAME base mgmt uses,
    `./infrastructure/dragonfly`. ONE thing pushed (Flux Kustomization CR); no
    per-cluster values/secrets. The Dragonfly INSTANCE is app-owned by the
    consuming repo (e.g. atlas production's zot registry uses one as its Redis
    remoteCache), NOT this add-on. Default OFF.
  - `kro.yaml` (`dependsOn: flux-instance`, label `.../kro`) — kro via a Flux
    takeover of `./infrastructure/kro` (one Flux Kustomization CR). RGDs and
    their instances belong to the app repos. Default OFF; production on.
  - `kyverno.yaml` (`dependsOn: flux-instance`, labels `.../oidc-rbac` AND
    `.../kyverno` — same switch as oidc-rbac) — Kyverno + OIDC guardrails via Flux
    takeover. TWO Flux Kustomization CRs pushed: `kyverno`
    (`./infrastructure/kyverno`, the chart) then `kyverno-policies`
    (`./infrastructure/kyverno/policies`, `dependsOn: kyverno`). See the
    `kyverno/` component entry for the policies.
  - `gateway-api-crds.yaml` (`dependsOn: flux-instance`, ALL workload clusters,
    no opt-in) — Gateway API CRDs (cert-manager gateway-shim needs them).
  - `gateway-api.yaml` (label `.../gateway-api`) — TWO profiles: `gateway-api`
    (`dependsOn: gateway-api-crds`) pushes kgateway CRDs + controller Flux
    Kustomizations; `gateway-api-resources` (`dependsOn: [gateway-api,
cert-manager]`) pushes the Gateway (`*.cluster.rpcu.lan`, `vault-issuer`),
    GatewayParameters, wildcard Certificate, HTTPRoute, ListenerPolicy. Split
    so CRs land AFTER CRDs. The `cert-manager` edge is REQUIRED: the resources push
    a `Certificate` (cert-manager.io/v1, issuerRef `vault-issuer`) + an HTTPS
    listener terminating TLS with the cert-manager-minted secret; without it the CR
    apply fails `no matches for kind "Certificate"`. NO CYCLE — cert-manager only
    `dependsOn: gateway-api-crds` (the always-on CRD-only profile), not
    `gateway-api`/`gateway-api-resources`. Chihiro enforces this via the field
    descriptions: enabling **Gateway API** requires **Cert-Manager Vault Issuer**.
    **Sveltos owns** GatewayParameters `gwp-static-ip`, HTTPRoute `https-redirect`
    and ListenerPolicy `upgrades` on workload clusters; its copies carry
    `kustomize.toolkit.fluxcd.io/prune: disabled` so Flux never prunes them.
    Flux applying the openstack copies too made the two fight (GWP generation
    70+, envoy rolled every 10-30 min). The pushed `kgateway` Flux Kustomization
    `$patch: delete`s all four openstack objects from `infrastructure/kgateway`
    (each patch `target` must be its own kind — a mis-targeted delete is a no-op).

- **cluster-api-operator/** (v0.27.0, ns capi-operator-system) — chart-managed
  cert-manager disabled; providers managed separately.
- **cluster-api-providers/** — provider CRs (`operator.cluster.x-k8s.io/v1alpha2`):
  CoreProvider cluster-api v1.14.0, BootstrapProvider kubeadm v1.14.0,
  ControlPlaneProvider kubeadm v1.14.0, InfrastructureProvider openstack/CAPO
  v0.14.7 (configSecret capo-variables), ControlPlaneProvider kamaji v0.20.0.
  `namespaces.yaml` (capi-system, capi-kubeadm-_-system, capo-system).
  `clusterctl._/v1alpha3`inventory CRs are EXCLUDED (CRD not installed by the
operator).`capo-variables`is created **manually** (README). ORC is a hard
  CAPO dependency but is a plain Flux Kustomization, NOT a provider CR.
 `rbac-kamaji-bootstrap.yaml`(ClusterRole+Binding
 `capi-kubeadm-bootstrap-kamaji-read`) grants the kubeadm bootstrap SA
  (`capi-kubeadm-bootstrap-manager`in`capi-kubeadm-bootstrap-system`)
  get/list/watch on `kamajicontrolplanes`. REQUIRED since CAPI v1.14.0
  (PR #13433): the bootstrap controller reads `Cluster.spec.controlPlaneRef`to
  resolve the control-plane version, and on Kamaji-backed clusters that`get`   is forbidden without this bridge (upstream bootstrap RBAC only covers
  `kubeadmcontrolplanes`).
- **orc/** (v2.5.0) — standalone, fetched by URL (CAPO image resolution).
- **kamaji/** (chart `0.0.0+latest`, image `clastix/kamaji:26.12.5-edge`, ns
  kamaji-system) — hosted control-plane manager. `helmrelease-crds.yaml`
  (`kamaji-crds` chart, owns the 3 CRDs) → `helmrelease.yaml`
  (`dependsOn: kamaji-crds`); values via the `kamaji-values` ConfigMap
  (`configMapGenerator`, `disableNameSuffixHash`). Consumed by mgmt AND by
  workload clusters that reconcile this same path — **atlas**
  `clusters/production/kamaji.yaml` sources it from the argus GitRepository and
  patches ONLY `kamaji-etcd.clusterDomain: production.local`, inheriting
  everything else (Helm merges `valuesFrom` first, then inline `values`).
  ⚠️ **Everything etcd/datastore-related lives under the `kamaji-etcd:` SUBCHART
  key** (Chart.yaml `condition: kamaji-etcd.deploy`). Top-level `etcd:` and
  `datastore:` are NOT chart keys — Helm ignores unknown top-level keys
  **silently**; verify with `helm show values` before adding. `gatewayAPI.enabled`
  IS a chart key now (adds `--enable-gateway-api`) and must stay `true`: since
  26.10.4-edge Gateway API support is off by default, and then the webhook
  rejects every update to a TCP with `spec.controlPlane.gateway` (platform and
  test TCPs on production's Kamaji). ⚠️ `0.0.0+latest` never changes version, so
  Flux never re-runs `helm upgrade` for `kamaji-crds` on its own: the CRDs stay
  at whatever was first installed. After an image bump, refresh them by hand:
  `flux reconcile source helm kamaji -n kamaji-system`, then
  `flux reconcile hr kamaji-crds -n kamaji-system --force`, then the controller.
  `kamaji-etcd.persistentVolumeClaim.storageClassName` is deliberately left
  UNSET: StatefulSet `volumeClaimTemplates` are immutable and the live etcd
  StatefulSets on mgmt + production were both created without it (inheriting the
  default Cinder SC), so setting it now would fail every upgrade with
  `updates to statefulset spec ... are forbidden`. kamaji-etcd runs
  `--heartbeat-interval=500 --election-timeout=5000` (`extraArgs`; defaults
  100/1000 caused leader-election storms on Ceph-backed members) and a hard
  `topologySpreadConstraints` (maxSkew 1, `nodeTaintsPolicy: Honor`) on top of
  the preferred anti-affinity, which alone let all 3 mgmt members share one
  worker. See §8 "Kamaji".
- **cluster-api-templates/** — versioned base templates (`OpenStackClusterTemplate`
  / `KubeadmControlPlaneTemplate` / `KubeadmConfigTemplate` / `OpenStackMachineTemplate`),
  split per-component with `-vN` suffixes; per-cluster values are ClusterClass
  variables via patches. **The ClusterClasses themselves moved to
  `cluster-api-clusterclasses/`** (own Flux Kustomization, `dependsOn:
cluster-api-templates`, which now runs `wait: true` — templates are statusless
  CRs so kstatus reports them Ready as soon as they exist). WHY THE SPLIT: with
  the ClusterClass and its templates in ONE Kustomization there is no intra-set
  apply ordering, so a `-vN` templateRef rotation lets the ClusterClass reconcile
  against a not-yet-present template → topology/templateRef error that marks the
  WHOLE Kustomization NotReady, dragging the valid templates down and retrying
  forever. The split lands templates first, then the ClusterClasses adopt them.
  See `README.md` for the variable table + `-vN` rotation.
  - `clusterclass.yaml` `openstack-default` — variables: identityRef,
    externalNetworkId, managedSubnetCIDR/AllocationPools, imageName,
    controlPlaneFlavor, workerFlavor, sshKeyName, apiServerFloatingIP, **oidc**.
    `infrastructure.templateRef` → `openstack-default-cluster-v3`. `oidc` is an
    `enabledIf` patch appending `--oidc-*` apiserver flags (targets the shared
    Zitadel `kubernetes` PKCE client, no secret). clientID copied by hand;
    enabling rolls control-plane machines. Group claim = bare names
    (`kube-admin`/`kube-user`), so `usernamePrefix`/`groupsPrefix` empty; RBAC at
    `clusters/mgmt/apps/kubernetes-rbac/`.
  - `clusterclass-v1.yaml` `openstack-default-v1` — legacy class pinning the `-v2`
    infra templateRef for existing clusters (e.g. `mgmt`); `OpenStackCluster.spec`
    is immutable so live clusters can't rotate the infra templateRef.
  - `templates/controlplane*.yaml` — `-v1`; `-v2` adds kubelet
    reserved/eviction flags + kube-controller-manager monitor periods; `-v3` adds
    `encryptionAlgorithm: ECDSA-P256` (cheaper TLS handshakes, §8); `-v4` broken
    (`--watch-cache-sizes`); **`-v5` CURRENT** (=`-v3` minus the broken flag);
    `-v6` prepared/NOT referenced (apiserver memory-tuning flags).
  - `templates/bootstrap*.yaml` — worker `-v1`; `-v2` (kubelet reserved/eviction,
    used by openstack-default + openstack-kamaji).
  - `templates/infracluster.yaml` — `-v1`/`-v2`/`-v3` (ClusterClass → `-v3`).
    `managedSecurityGroups.allowAllInClusterTraffic: true` + only `0.0.0.0/0`
    rules (SSH, DNS egress, NodePort 30000-32767). **`-v3` REMOVES explicit
    `remoteManagedGroups` Cilium rules** — they collide with allow-all → hard
    `409 SecurityGroupRuleExists` (§8). `identityRef` hardcoded `mgmt-cloud-config`.
  - `templates/machines.yaml`, `namespace.yaml` (`mgmt`).
  - Kamaji variants exist (`clusterclass-kamaji*`, `infrakamaji.yaml` with
    `openstack-kamaji-cluster-v5` etc.).

  > **Per-pool worker flavors:** instantiate `default-worker` any number of times
  > under `machineDeployments[]`, override `workerFlavor` (default `xlarge`) /
  > `imageName` / `sshKeyName` per pool via `variables.overrides`.
  > `controlPlaneFlavor` and cluster-wide values can't be per-pool.

  > `cluster-api-templates` `dependsOn: cluster-api-providers` only and now runs
  > `wait: true` (templates are statusless CRs). The `mgmt-cloud-config` secret is
  > in `capo-identity`. The **ClusterClasses live in `cluster-api-clusterclasses/`**
  > (`dependsOn: cluster-api-templates`, `wait` OMITTED — with `wait: true` a `-vN`
  > rotation can wedge the topology controller). The `clusters` Flux Kustomization
  > (the `Cluster` CR) now `dependsOn: cluster-api-clusterclasses`. The `Cluster`
  > CR is at `clusters/mgmt/clusters/mgmt.yaml` (`classRef.name: openstack-default-v1`).
  > MIGRATION NOTE: an in-use ClusterClass is protected from deletion by the CAPI
  > `validation.clusterclass.cluster.x-k8s.io` webhook (verified live), so a stray
  > prune can't destroy `openstack-default`/`openstack-kamaji`.

- **capo-identity/** — ESO projects `capo-variables` (capo-system) →
  `mgmt/mgmt-cloud-config`. Split from templates for blast-radius isolation.
  `caProvider.namespace` must be empty on a namespaced SecretStore.
- **capi-janitor/** (mgmt only, ns capi-janitor-system) — the
  capi-janitor-openstack-go operator (Go rewrite of cluster-api-janitor-openstack,
  azimuth-cloud/capi-janitor-openstack-go), built reproducibly by `../capo-janitor`
  (Nix) and published to `zot.rpcu.io/public/capi-janitor-openstack-go:latest`
  (public repo → no imagePullSecret). **Plain manifests** (namespace / SA /
  ClusterRole / ClusterRoleBinding / single-replica Recreate Deployment), not the
  upstream Helm chart — same direct-manifest approach as openstack-exporter/ORC.
  Watches CAPO `OpenStackCluster` CRs; adds finalizer `janitor.capi.stackhpc.com`;
  on deletion authenticates with `spec.identityRef` and purges OCCM/Cinder-CSI
  leftovers (FIPs, Octavia LBs `kube_service_<cluster>_*`, SGs, Cinder
  volumes+snapshots, appcred) BEFORE CAPO tears down the network (avoids the
  OCCM-LB-holds-network deadlock), then removes its finalizer. The cluster name it
  matches tagged resources against comes from the **`cluster.x-k8s.io/cluster-name`
  label** on the OpenStackCluster (falling back to `metadata.name`) — CAPI's
  topology controller propagates that label onto the generated OpenStackCluster
  automatically (verified live: `mgmt`, `production`), so NO ClusterClass/CR change
  is needed; do NOT hardcode a literal cluster-name in the shared
  OpenStackClusterTemplate. Env: `CAPI_JANITOR_DEFAULT_VOLUMES_POLICY=delete`
  (per-cluster override via the `janitor.capi.stackhpc.com/volumes-policy`
  annotation), `CAPI_JANITOR_RETRY_DEFAULT_DELAY=60`. Health probes on `:8081`
  (`/healthz`/`/readyz`); RBAC mirrors the upstream kubebuilder markers
  (openstackclusters get/list/watch/patch/update; secrets get/delete; events
  create; namespaces + CRDs read).
- **yaook-operator/** (v3.10.0, ns yaook) — CRDs + per-service operators (infra,
  keystone, keystone-resources, glance, cinder, nova, nova-compute, neutron, neutron-ovn,
  horizon, octavia, designate, cds, barbican v2.2.0). cinder-operator joined Flux on 2026-12-20 (it was an orphan hand-installed Helm
  release 1.2.0 that never knew 2026.1, so Cinder sat on 2025.1; stepped 2025.1 → 2025.2 → 2026.1 the same day — yaook OpenStack releases are SINGLE_RELEASE steps). Operator upgrades are
  control-plane only for the hypervisors: per-node pods (nova-compute, OVN
  agents) use `TemplatedRecreatingStatefulSet` → any template/image change only
  flags `RequiresRecreation` and, with `preventDeletion: true`, the nodes are
  never evicted — they keep their old pods until refreshed by hand (§8). Every
  MariaDB restarts on each upgrade (≈5-10 min API outage; 3.7.0's preStop hook
  hung up to 570s — fixed in 3.8.0). 3.8.0 made `OctaviaDeployment.spec.logging` required: `octavia.yaml` sets `logging: {}` (no-op without `networking.logSubnetCIDR`). 3.9.0: Neutron API on uwsgi — `neutron.yaml` `api.wsgiProcesses` MUST equal `api_workers` (both 4, LP#2155306). + SecretStores/ExternalSecrets
  (crossplane creds, rook-ceph cinder/glance) + `gateway/` HTTPRoutes +
  BackendTLSPolicies (TLS re-encrypt to backends w/ RPCU bundle CA).
- **yaook/** — service Deployment CRs (`yaook.cloud/v1`), dependsOn yaook-operator
  - external-secrets. **Every `database` sub-section carries `resources` on
    mariadb-galera + proxy sidecars** (BestEffort-starvation fix, §8).
    **API replicas = 1 everywhere except keystone-api (2)**: nova-api, placement,
    nova-metadata, neutron-api, glance-api and horizon went 2 → 1 on 2026-12-23
    (~6 GiB of hypervisor RAM). Keystone stays at 2 because every client
    (CAPO, OCCM, Cinder CSI, Horizon) authenticates through it. Cost: a pod restart
    is a short API blip, and yaook's `minAvailable: 33%` PDBs allow 0 disruptions at
    1 replica, so a `kubectl drain` of a hypervisor must delete those pods by hand
    (cinder-api/octavia-api already worked like that):
  * `keystone.yaml`, `glance.yaml` (`show_image_direct_url: true` for RBD COW
    clones — images must be raw; `image_size_cap` 20 GiB, yaook's 5 GiB default
    rejected the ~5.5 GB raw hephaestus-kaas images with 413), `cinder.yaml`,
    `octavia.yaml`.
  * `horizon.yaml` + `horizon-branding/` — RPCU theme (homepage palette, raccoon
    logo), mounted through `extraSettings` next to `_10_websso.py`:
    `_20_rpcu_branding.py` puts `local_settings.d/rpcu/` first in the Django
    template dirs, `custom_head_js.html.tmpl` overrides the empty
    `horizon/_custom_head_js.html` and inlines `rpcu.css` (colours), `material.css` (Material 3 shapes, type, spacing;
    Roboto from the image's `/static`) and `rpcu-images.css`
    (logos as data URIs) on every page, `500.html.tmpl` extends the stock one (`.tmpl`: prettier breaks Django templates). Inline
    because the image compiles its styles at build time and Apache serves only
    `/horizon/static`. The CSS is rendered by Django: no `{%`, `{{` or `{#`.
    `kustomizeconfig.yaml` propagates the ConfigMap hash into the CR, so a theme
    edit rolls the Horizon pod. Recheck the selectors on a Horizon release bump.
  * `_30_fast_yaml.py` (ConfigMap `horizon-settings`) — makes Horizon's
    `yaml.safe_load` use libyaml. Each of its 5 WSGI workers parses the default
    policies on its first signed-in page: 3.4s → 0.4s. Workers still start cold
    after every pod restart (~2s of app loading).
  * `externalsecret-oidc.yaml` — Keystone's Apache vhost (`keystone-vhost-conf`)
    for Zitadel websso via mod_auth_openidc. `OIDCCryptoPassphrase` comes from a
    `Password` generator with **`refreshPolicy: CreatedOnce`**: Apache reads it
    only at start, and the old hourly refresh left keystone-api pods started at
    different times with different passphrases → `/redirect_uri` on the other
    pod failed with "unable to restore state" (Horizon login 400, 2026-12-23
    after lucy's reboot). Rotating: delete Secret `keystone-vhost-conf`, then
    restart ALL keystone-api pods together.
  * `neutron.yaml` — `setup.ovn` sets `resources` on EVERY OVN component (NB/SB
    ovsdb + ssl-terminators, relay, northd, per-node controller.\*); no CPU limits;
    no mem limit on `ovs-vswitchd` (§8). CRD has no priorityClassName knob.
  * `nova.yaml` — libvirt tuning: `disk_cachemodes: [network=writeback]`
    (**MUST be a LIST** — a scalar → `ConfigurationInvalid` + rolling recreate on
    2.4.0), `hw_disk_discard: unmap`, `live_migration_permit_auto_converge: true`,
    `resume_guests_state_on_host_boot: true`. Four DBs (api/cell0/cell1/placement).
  * `designate.yaml` — `policy:` OR-s `role:dns_manager` into recordset CRUD +
    zone/recordset READ (write keeps the PRIMARY guard); zone create/update/delete
    NOT granted. `powerdns.database`/`.proxy` carry resources (§8). CRD exposes no
    resources for the PowerDNS server pod or the Galera ssl-terminator.
  * `barbican.yaml`, `ca-cert.yaml`.
  * `disruptionbudget.yaml` — `YaookDisruptionBudget nova-compute` (match-all,
    `maxUnavailable: 1`, `disruptiveMaintenance: true`, `preventDeletion: true`).
    Any `novaComputeConfig` edit triggers a rolling eviction (§8). One budget per
    node max.
  * `nova-compute-ssh-fix.yaml` — tactical CronJob (every 5min) appending
    `IdentityFile` to each nova-compute pod's ssh_config (image bug, §8). Selects
    `state.yaook.cloud/component=compute,parent-plural=novacomputenodes`; uses
    `docker.io/alpine/k8s` (NOT distroless kubectl images). Racy; force now:
    `kubectl create job -n yaook --from=cronjob/nova-compute-ssh-fix nova-ssh-fix-now`.
  * `wsgi-processes-policy.yaml` — `MutatingAdmissionPolicy` injecting
    `WSGI_PROCESSES` into nova-api (4), nova-metadata (2) and placement (4)
    pods at CREATE. The NovaDeployment CRD has no `wsgiProcesses` (and
    `osapi_compute_workers`/`metadata_workers` are ignored under `mod_wsgi`), so
    the image default of 10 processes applied (§8 "yaook API memory").
  * `nova-scheduler-policy.yaml` — same technique, mounts the
    `nova-scheduler-load` ConfigMap (`nova-scheduler/rpcu_load.py`) into the
    nova-scheduler pods (§8 "VM spreading"). Restart them after changing the file.
- **vault/** (chart v0.30.0, mgmt) — HA Raft (no Consul). `server.standalone: false`,
  `server.ha.raft.enabled: true` + `setNodeId: true`, `global.tlsDisable: true`
  (TLS at Gateway), **readinessProbe on / livenessProbe off** (sealed pods must
  not be killed), Ingress off, PVC 10Gi `cinder-delete`. `httproute.yaml`
  `vault.mgmt.rpcu.lan`. Every pod starts **sealed**; `infrastructure/vault-unsealer/` (vault-unseal-controller, `Unseal` CR `internal-vault`) unseals restarted pods within seconds, so drains and chart upgrades need no human. **Backup** (`backup.yaml`): CronJob `vault-backup`, nightly 01:50 UTC, Raft snapshot → restic → Garage on sunraku (`rpcu-backups/vault-mgmt`, 7 daily + 4 weekly). Logs in as SA `vault/vault-backup` through `clusters/mgmt` (`clusters/mgmt/crossplane/vault/vault-backup.yaml`: snapshot + Garage credentials only). Keep its image on the server's version. Restore needs things kept OUTSIDE Vault: see `infrastructure/vault/README.md`. Also
  hosts PKI intermediate `pki-int` (chained under `root-mgmt`) — CSR signed once
  by hand (README).
- **fluxcd/operator/** — Flux operator v0.66.0 ONLY (no ServiceMonitor). This
  base is pushed to EVERY workload cluster by the mandatory `flux-instance`
  spine, so it must NOT carry a ServiceMonitor (CRD absent on monitoring-less
  clusters → `no matches for kind "ServiceMonitor"`).
- **fluxcd/monitoring/** — the split-out headless `flux-metrics` Service +
  `flux-controllers` ServiceMonitor (port 8080, label `release:
kube-prometheus-stack`, SM in ns `monitoring`). Deployed ONLY where the
  Prometheus Operator CRDs exist: `clusters/{mgmt,openstack}/flux-operator.yaml`
  each add a `flux-metrics` Kustomization (`dependsOn: monitoring`), and the
  `monitoring` Sveltos profile pushes this path to opt-in workload clusters (see
  §8 "monitoring-gated ServiceMonitors").
  **fluxcd/instances/flux.yaml** — FluxInstance (kustomize/helm `--concurrent=2`;
  all controllers tmpfs `emptyDir medium: Memory` with sizeLimits + raised mem
  limits: source-controller `data` 1Gi/`tmp` 256Mi @ 2Gi; kustomize/helm `temp`
  512Mi @ 1536Mi).

---

## 2. Technologies & Dependencies

- **GitOps**: Flux CD v2.x, Flux Operator v0.66.0, Kustomize, Helm.
- **Networking**: Cilium v1.18.6, Gateway API v1alpha3 (exp), kgateway v2.2.2,
  L2 announcements on eno1.4000.
- **Storage**: Rook/Ceph v21.2.2 (RBD + S3), external-snapshotter v8.6.0 (mgmt).
- **OpenStack**: Yaook operators v2.2.0 (charts.yaook.cloud); operators infra,
  keystone(+resources), glance, nova(+compute), neutron(+ovn), horizon, octavia,
  designate, cds, barbican. `dns_manager` = narrow custom Keystone role
  (recordset CRUD + zone/recordset read; no zone write) —
  `clusters/mgmt/crossplane/openstack/cloud-controller-dns.yaml`.
  `hephaestus-ci` = admin-project app-cred (`member`, access rules limited to
  Glance image list/create/upload/delete) used by the hephaestus GitHub
  workflow to publish PUBLIC CAPO images; glance.yaml policy
  `publicize_image: role:admin or (role:member and project_id:<admin>)` —
  `clusters/mgmt/crossplane/openstack/hephaestus-ci.yaml`.
- **Certs**: cert-manager v1.19.2.
- **DNS**: ExternalDNS v0.21.0 (chart v1.21.1, Designate, mgmt).
- **Crossplane**: v2.2.0.
- **Cluster API**: capi-operator v0.27.0; CAPI core v1.13.2; kubeadm
  bootstrap/control-plane v1.13.2; CAPO v0.14.4; ORC v2.5.0; clusterctl v1.12.x.
- **Cloud provider**: OCCM chart v2.35.0 / app v1.35.0.
- **Dev tools**: Nix/NixOS flakes, Direnv, DevEnv, pre-commit (shellcheck,
  nixfmt-rfc-style, prettier). devenv commands: jq, yq, runme, code-server,
  go-task, fluxcd, kustomize, kubernetes-helm, kube-capacity, openstackclient,
  sveltosctl (v1.9.0).

### Helm Chart Versions

| Component            | Version | Repository                                     |
| -------------------- | ------- | ---------------------------------------------- |
| cert-manager         | v1.19.2 | jetstack/cert-manager                          |
| cilium               | v1.18.6 | cilium/cilium                                  |
| kgateway             | v2.2.2  | oci://cr.kgateway.dev/kgateway-dev/charts      |
| rook                 | v1.20.1 | rook-release/rook-ceph                         |
| ceph-csi-drivers     | 1.0.3   | ceph.github.io/ceph-csi-operator               |
| crossplane           | 2.2.0   | charts.crossplane.io/stable                    |
| external-secrets     | 2.3.0   | charts.external-secrets.io                     |
| yaook-crds/ops       | 2.2.0   | yaook.cloud                                    |
| capi-operator        | 0.27.0  | kubernetes-sigs.github.io/cluster-api-operator |
| openstack-ccm        | 2.35.0  | kubernetes.github.io/cloud-provider-openstack  |
| openstack-cinder-csi | 2.35.0  | kubernetes.github.io/cloud-provider-openstack  |
| ceph-csi-cephfs      | 3.15.0  | ceph.github.io/csi-charts                      |
| external-dns         | 1.21.1  | kubernetes-sigs.github.io/external-dns/        |
| openstack-exporter   | 1.6.0   | ghcr.io/openstack-exporter/openstack-exporter  |
| kyverno              | 3.9.0   | kyverno.github.io/kyverno                      |
| kro                  | 0.11.0  | oci://registry.k8s.io/kro/charts               |

Sync interval 5m (openstack-exporter 60s SM).

---

## 3. Key Configuration Details

- **Git**: `git@github.com:RPCU/argus.git`, branch `main`, sync 1m, GPG signing,
  SSH auth. Dev branches: dev, dev-vic, ciliumlb.
- **Flux sync** (`infrastructure/fluxcd/instances/flux.yaml`): Flux 2.x; source,
  kustomize, helm, notification controllers; path `./clusters/PLACEHOLDER`;
  `--concurrent=2`; tmpfs ephemeral storage; interval 1m.
- **openstack network**: API 10.0.0.5:6443; VLAN eno1.4000; Cilium `--devices`
  `eno1.4000,br-ex,br-int` (OVN bridges required — §8); L2 on eno1.4000; LB IPs
  10.0.0.240-253 (kgateway).
- **mgmt network**: node subnet `192.168.1.0/24`, allocation pool from `.11`.
- **Ceph**: rook-ceph, 3 mons (lucy, makise, quinn), NVMe, v21.2.2, dashboard on.
- **Formatting**: `.yamllint` (document-start + line-length disabled, indent 2),
  `.prettierrc.yaml` (`proseWrap: preserve`, tabWidth 2, spaces). treefmt/prettier
  does NOT fix inline-comment spacing or YAML doc-start markers.
- **Kubeconfigs**: `~/.kube/configs/rpcu/`.

---

## 4. Deployment & Sync Process

### openstack cluster order

flux-operator → fluxcd → core (cert-manager, cert-manager-issuer, trust-manager,
gateway-api, kgateway-crds→kgateway, cilium, crossplane chain, external-secrets,
rook setup→csi-drivers→configs [health-gated on CephCluster], yaook-operator).

### mgmt cluster order (self-management target)

1. flux-operator → 2. fluxcd → 3. cilium (LB disabled) → 4. cert-manager
   (+ gateway-api → kgateway-crds → kgateway [mgmt-patched] + cert-manager-issuer)
   → 5. external-secrets → 6. cluster-api-operator → 7. orc → 8. cluster-api-providers
   (CoreProvider first) → 9. cluster-api-templates → capi-janitor (`dependsOn:
cluster-api-providers`) → 10. capo-identity (`wait: false`)
   → 11. openstack-ccm-identity (`wait: false`) → 12. openstack-ccm →
2. external-snapshotter-crds → 14. external-snapshotter → 15. openstack-cinder-csi
   → 16. internal-dns (`wait: false`; `auth_url` = gateway endpoint) → 17. crossplane
   → 18. crossplane-zitadel → 19. crossplane-resources (`prune: false`) →
3. chihiro → 21. dragonfly-operator → 22. kubernetes-rbac → 23. sveltos
   (`prune: true`; pushes the opt-in ClusterProfiles listed in §1; `wait: false`) →
4. vault (dependsOn kgateway + openstack-cinder-csi; sealed until unsealed;
   hosts `pki-int` signed once by hand).

### Health checks

`rook.yaml` health-gates `CephCluster/rook-ceph` (rook-ceph ns), 5m timeout.

### Pre-commit test

`devenv.enterTest`: `hello | grep "Welcome"`.

---

## 5. Making Changes

### Common tasks

- **Bump a chart**: edit `infrastructure/<c>/helmrelease.yaml` `spec.chart.version`;
  `fluxcd reconcile helmrelease <name> -n <ns> --with-source`.
- **New cert issuer**: add to `clusters/openstack/cert-manager-issuer/` + its
  `kustomization.yaml`.
- **Cilium policy**: edit `clusters/openstack/cilium.yaml` patches; verify in toolbox.
- **Ceph**: edit `infrastructure/rook/configs/*`; health checks must pass.

### Dev workflow

feature branch → YAML edits → `pre-commit run --all-files` → `fluxcd` test →
commit (`feat: ...`) → push → PR.

### Dependency Updates (Renovate)

`renovate.json5` drives update PRs. **Self-hosted** in GitHub Actions
(`.github/workflows/renovate.yaml`), **no auto-merge**, batched Monday
(Europe/Paris). Runs hourly + `workflow_dispatch`; Renovate's `schedule` gates
PR creation. Auth: short-lived token from the org `rpcu-bot` App (app_id
`3164565`) via `actions/create-github-app-token@v1`, using org secrets `APP_ID`

- `PRIVATE_KEY`. The App needs **Workflows: read/write** (pinGitHubActionDigests
  edits `.github/workflows/*`). Exclude argus from the Mend-hosted `renovate` App
  (app_id `2740`) to avoid double-runs.

Tracks: Flux HelmReleases/HelmRepositories (HTTP+OCI); helm-values images;
custom regex managers — (1) kustomize bases via release-download/raw URLs →
github-releases (orc, gateway-api, dragonfly); (2) `?ref=vX` bases →
github-releases (external-snapshotter); (3) Crossplane packages → docker;
(4) CAPI provider `version:` via inline `# renovate:` markers; (5) Sveltos inline
`helmCharts chartVersion:`; (6) helm-values `tag:` without sibling repository
(kamaji); (7) plain `image:` → docker (rook ceph pinned `v21.2.2`, grouped;
chihiro).

**NOT Renovate-managed:** npins (`.github/workflows/npins-update.yaml`, 6h) and
yaook OpenStack releases (`.github/workflows/yaook-releases.yaml`, weekly —
`targetRelease` in CRs; verify upgrade path before merge). Grouping: yaook ops,
openstack cloud-provider, CAPI providers, cilium, flux-operator; `major`
un-batched + labelled. kamaji chart pinned `0.0.0+latest` (image tracked only).
Adding a dep: standard HelmRelease/values images auto-picked; otherwise add a
`# renovate: datasource=... depName=...` marker. Validate:
`npx --package renovate -- renovate-config-validator renovate.json5`.

---

## 6. Git Hooks & Code Quality

Pre-commit: shellcheck, nixfmt-rfc-style, prettier, treefmt.
`pre-commit run --all-files` (or a specific hook). Auto-format on commit.

---

## 7. Documentation & Resources

Docs: <https://docs.rpcu.io/gitops/>. Upstream: fluxcd.io, docs.cilium.io,
gateway-api.sigs.k8s.io, kgateway.dev, rook.io, cert-manager.io, docs.crossplane.io.
Git aliases: `git br`, `git lg`, `git s`, `git sw`, etc.

---

## 8. Important Notes for AI Agents (traps & incidents)

### RPCU CAs (rotation of the leaked root-rpcu, 2027-01-02)

`root-rpcu`'s private key sat in public git (d8b1c09, 2026-08-02:
`clusters/mgmt/cert-manager-issuer/root-rpcu.yaml`, a copy of the Secret with
`tls.key`). **Never commit a CA Secret: other clusters need only `ca.crt`.**
Replacements, keys generated in-cluster (`rotationPolicy: Never`), never copied:

- `rpcu-vpn-ca` (openstack, ns cert-manager, ClusterIssuer `rpcu-vpn`): critical
  name constraint `rpcu.vpn`; signs the gateway wildcard `rpcu-vpn-wildcard-tls`.
  The only RPCU CA trusted outside openstack: mgmt `rpcu-ca-public` (public certs
  only) → Sveltos `rpcu-bundle` → `rpcu-ca-trust` on every cluster, capi-janitor's
  inline bundle, nixbook `assets/certs/rpcu-ca.crt` (+ Zen/Firefox/Chrome
  policies). **TRANSITION:** its Certificate is issued BY the old `root-rpcu`
  (countersigned, same key), so the gateway chain also verifies for devices that
  only trust the old root; set `issuerRef` back to `selfsigned` when no device
  needs the old root (then any such device breaks).
- `rpcu-yaook-ca` (openstack, ns yaook): for the internal OpenStack certificates.
  Trusted by every yaook service (`infrastructure/yaook/ca-trust-patch.yaml`,
  `caCertificates`) and `rpcu-bundle`. **NOT YET IN USE:** `yaook-internal`
  (`ca-cert.yaml`) still signs the 58 internal certs with the old `root-rpcu`,
  whose copy in ns yaook was made by hand (2026-04-19).

**Remaining step (needs a window: hypervisor refresh):** the hypervisor pods
(nova-compute, neutron metadata agent, ovs-vswitchd) are frozen and their CA
bundles are **immutable** ConfigMaps (`nova-ca-certificates-*`,
`neutron-ca-certificates-*`): they only learn a CA when recreated, i.e. the
in-place per-node refresh below (~3 min VM network loss per node). The
`caCertificates` change already queued it (NeutronOVNAgents in the l2-lock
stand-off). Order: (1) per-node refresh so the hypervisors trust
`rpcu-yaook-ca`; (2) `yaook-internal` → `secretName: rpcu-yaook-ca`, then
`cmctl renew` every Certificate it issued (ns yaook; Issuer changes do not
reissue by themselves) — rolls the control plane again; (3) drop `root-rpcu`
from `rpcu-bundle`, delete the `root-rpcu` Certificate + Secret (ns cert-manager)
and the hand copy (ns yaook), `rpcu-vpn-ca` back to self-signed. PowerDNS and the
OVN NB/SB databases don't get `caCertificates` (immutable bundles too): they pick
up the new issuer when their own certs are reissued.

**Commit policy: DO NOT commit unless explicitly asked** (preview, diff, list
files, draft message). **File safety:** don't touch `.git/config`, lock files,
or Kustomization deps without updating parents; never commit secrets.
**Cluster safety:** test on dev branches; health checks must pass; verify
`fluxcd reconcile kustomization -n flux-system`; never force-delete cert-manager,
cilium, or rook. **Format before committing**; `kustomize build clusters/openstack/`.

Helpful: `fluxcd get kustomizations -A`; `ceph status`/`osd tree`/`pool ls`
(toolbox); `cilium status`; `kubectl get helmrelease/kustomization/gateway/httproute/backendtlspolicy -A`.

### Networking / Cilium

- **`socketLB.hostNamespaceOnly`**: base default `false`; openstack overrides to
  `true` (`clusters/openstack/cilium.yaml`) because its nodes host nested KVM VMs.
- **`--devices` must include `br-int` + `br-ex`** (openstack). With
  `kubeProxyReplacement: true` the eBPF datapath only processes named devices;
  tenant VM traffic enters via the OVN bridges. Omitting them drops VM↔node /
  VM↔Service flows. `--direct-routing-device` stays `eno1.4000`. Update if bridge
  names change.
- **OCCM replaces Cilium L2 LB on mgmt** (`clusters/mgmt/cilium.yaml`:
  `l2announcements.enabled: false` + `$patch: delete` pool/policy). Base keeps
  them for openstack.
- **CAPO managed SGs must open the Cilium overlay** via
  `managedSecurityGroups.allowAllInClusterTraffic: true` (covers VXLAN 8472,
  health 4240, Hubble 4244, ICMP). Without it cross-node pod/DNS fails.
  **Do NOT also add explicit `remoteManagedGroups` rules** — they duplicate the
  allow-all tuples → `409 SecurityGroupRuleExists` aborts the whole SG reconcile
  (fixed in `-cluster-v3`/`-kamaji-v5`). Keep only `0.0.0.0/0` rules
  (SSH/DNS/NodePort/10250).
- **CAPO managed SGs must open NodePort 30000-32767** (`0.0.0.0/0`) for Octavia
  LoadBalancer (VIP DNATs to `<node>:<nodePort>`) — else the LB floating IP times
  out at TCP despite correct VIP/FIP/DNS. In `-cluster-v2` (immutable → new `-vN`).
- **Kamaji CP must open kubelet 10250** (`0.0.0.0/0`) — the apiserver runs as
  mgmt pods outside the workload SGs, so `logs`/`exec`/`top` proxy fails. In
  `-kamaji-cluster-v3`. Kubeadm class already covers this via node-to-node.
- **OCCM health monitor timeouts** → intermittent `TLS handshake timeout` on LB
  backends. Fix: explicit `monitor-delay=10s`/`monitor-timeout=10s`/
  `monitor-max-retries=3` in `openstack-ccm-identity/externalsecret.yaml` (OVN
  defaults ~5s are too aggressive; a healthy backend answers <1s).
- **Tenant MTU**: keep `ml2.path_mtu: 1342` (`neutron.yaml`). Neutron geneve MTU =
  `min(global_physnet_mtu, path_mtu) − 58`. Underlay carries 1400 (proven with
  `ping -M probe`). Do NOT raise (jumbo isn't clean end-to-end) or lower.
- **Cilium auto-MTU inherits `br-int` and poisons the underlay PMTU** (openstack,
  ROOT CAUSE of the long TLS-handshake black hole). Cilium auto-detects MTU as
  the MIN across `--devices`; `br-int` is tenant-sized (1284), so Cilium adopted
  1284 as its HOST MTU and, with `packetizationLayerPMTUDMode: always`, emitted
  ICMP frag-needed for ordinary underlay traffic → peers cache PMTU 1284 → geneve
  left 1226 while Neutron advertises 1284 = 58-byte black hole BOTH directions.
  Feedback loop, so tuning `path_mtu` can't fix it. **Fix: pin `MTU: 1400` in
  `clusters/openstack/cilium.yaml`.** Do NOT remove `br-int` from `--devices`.
  Signature: TCP connects but TLS never completes; LB VIP east-west OK, same
  service via floating IP fails. Rollout: existing VMs keep old MTU until ports
  recreated (roll via CAPI; stopgap `ip link set <if> mtu 1284`). External VPN
  clients: `ip route replace <fip> dev wt0 mtu 1200` until the pin rolls out.
- **Cilium 1.19 `packetizationLayerPMTUDMode: blackhole`** (new default, not in
  1.18.6) silently drops cross-node TCP > route MTU (no ICMP). Pod MSS 1302 >
  route MTU 1292. Fix: `pmtuDiscovery.enabled: true` +
  `packetizationLayerPMTUDMode: "always"` in `infrastructure/cilium/values.yaml`
  - `infrastructure/sveltos/clusterprofiles/cilium.yaml`. Check `helm show values`
    on Cilium bumps for new `pmtuDiscovery` defaults.
- **CiliumLocalRedirectPolicy `addressMatcher` on a Service-owned IP is REFUSED
  on Cilium ≥1.20** (kamaji-apiserver-proxy, 2026-08-11). The proxy LRP redirects
  the `kubernetes.default` ClusterIP (`10.107.0.1:443`) to a node-local Caddy. On
  1.18 an `addressMatcher` on that raw ClusterIP worked; on **1.20 Cilium hard-
  refuses** it because the IP is owned by the `default/kubernetes` Service —
  `level=error msg="LocalRedirectPolicy matches an address owned by an existing
service => refusing to override"`. `cilium-dbg lrp list` STILL shows the mapping
  (CR accepted) so it looks fine, but the eBPF LB map is never rewritten:
  `cilium-dbg service list` shows the frontend as plain `ClusterIP` (non-routable,
  0 backends), NEVER `LocalRedirect`, so in-cluster apiserver traffic black-holes.
  **Restarting the agent cannot fix it** (the refusal is re-emitted every boot —
  this is what wedged the (now-removed) dike controller into an infinite cilium-
  agent restart loop). Fix: **`serviceMatcher` (serviceName `kubernetes`, ns
  `default`)**, which is the supported way to redirect a Service-owned frontend
  (Cilium swaps the ClusterIP entry for a `LocalRedirect` one). serviceMatcher
  adds two hard namespace rules (both verified live): (1) the LRP must live in the
  SAME namespace as the target Service (else "Rejecting malformed ... kubernetes
  service namespace does not match with the CiliumLocalRedirectPolicy namespace");
  (2) the LRP backend pods must live in the LRP's own namespace. So the ENTIRE
  proxy stack (LRP + Caddy DaemonSet + Caddyfile ConfigMap + synced TLS/CA
  Secrets) MUST be in `default` — the old dedicated `kamaji-apiserver-proxy`
  namespace is gone. Verify: `cilium-dbg service list | grep LocalRedirect` shows
  `10.107.0.1:443 LocalRedirect 1 => <node-local Caddy>:6443 (active)` on every
  node. Do NOT revert to addressMatcher or a separate namespace.
- **Tenant API calls hang after production nodes are replaced** (2026-12-26): the
  `kamaji-apiserver-proxy` Caddy (and Vault, for platform logins) kept using a dead
  HTTP/2 connection for ~15 min; TCP accepts, requests time out, pods on that node
  crash-loop. The proxy now drops it after ~25s (`tcp_retries2=6` init container).
  Vault has no such fix: `vault-backend` on platform recovers by itself.

### Ceph

- **PG autoscaler breaks on overlapping CRUSH roots**: ALL pools must use
  nvme-classed rules, or `autoscale-status` is EMPTY and `pg_num` never grows
  (pools sat at `pg_num: 1`). Repo: `cephblockpool.yaml`/`cephfilesystem.yaml`
  `pg_autoscale_mode: on` + `target_size_ratio: 0.8`; `cephobjectstore.yaml`
  `deviceClass: nvme`. Any new pool (incl. Rook-implicit `.nfs`) must land on an
  nvme rule. Live one-time fixes: `replicated_nvme` rule + EC profile device-class.
- **OSD CPU over-reservation wedges OVN on quinn** (8 cores vs 12). OSD requested
  2 CPU (usage ~350m); freed by cutting to **500m** (`cephcluster.yaml`) — eviction
  protection comes from `system-node-critical`, not the request.
- **Single OSD full from too-few PGs on the dominant pool** (2026-07-10). "Full"
  is per-OSD: a 95% OSD blocks writes on ALL 14 pools at ~73% cluster usage. K8s
  thin-provisioning + replica-2 ×2 are invisible to it. `rpcu-fs-data0` (~70% of
  raw) was `pg_num: 32`; the upmap balancer balances PG COUNT, not bytes. Durable:
  split to 128 + `mgr/balancer/upmap_max_deviation 1` + `data0`
  `target_size_ratio: 0.8`. Ceph v19 mClock IGNORES `osd_max_backfills`; use
  `osd_mclock_profile high_recovery_ops` during drains (reset after). Set
  `target_size_ratio` on EVERY dominant pool.
- **Mon crash storm = containerd fd limit** (hephaestus). Reconnect storm hit the
  soft `nofile` 1024. Fix in hephaestus `nixosModules/kubernetes/default.nix`:
  `containerd LimitNOFILE = 1048576`. Check `/proc/1/limits` in a mon container.

### Nova / compute

- **ANY `novaComputeConfig` edit triggers a rolling eviction** (operator deletes
  each NovaComputeNode → cold-migrates VMs off — into the ssh bugs below). Now
  guarded by `disruptionbudget.yaml` (`preventDeletion: true`): the operator
  FLAGS `RequiresRecreation` instead of deleting; nodes sit flagged (intended
  steady state) until recreated by hand. Coverage must be total (match-all);
  one budget per node max (else `ConfigurationInvalid`). To apply a config, delete
  ONE NovaComputeNode at a time (lucy→makise→quinn), pre-empting the ssh bugs.
- **Cold-migration ssh, two bugs**: (1) `remote_filesystem_transport` must be
  `rsync` (fixed in `nova.yaml`; OpenSSH 9+ scp uses SFTP, not allow-listed) —
  reconciled only when the operator regenerates config (NOT mid-eviction).
  (2) `IdentityFile` missing from the image's ssh_config + nova home `/var/empty`
  → `Permission denied (publickey)`; **no CR fix** (durable fix is upstream);
  the `nova-compute-ssh-fix` CronJob live-patches it (lost on every pod restart).
  Unwedge: live-patch IdentityFile on all 3 pods, fix the source node's stale
  (immutable) config secret, `os-resetState` ERROR'd VMs to active (from a
  nova-api pod using `keystone-admin`), restart the eviction pod.

### Hypervisor partition (VMs vs pods) — 2026-09-28

lucy/makise/quinn run pods AND the CAPI VMs. qemu lives in `machine.slice`,
OUTSIDE kubepods, so kube-scheduler can't see VM memory and nova (8Gi
`reserved_host_memory_mb`) couldn't see pod memory — both double-booked the
same RAM. 2026-09-26 the NovaComputeNode rollout packed ~48Gi of VMs onto quinn
next to ~21Gi of pods → MemAvailable 0.3Gi for ~14h. Fix = a static per-host
split that BOTH schedulers enforce:

| host              | pods (kubelet allocatable) | VMs (placement budget) |
| ----------------- | -------------------------- | ---------------------- |
| lucy (12c/126Gi)  | ~46.7Gi / 8 cores          | 72Gi / 16 vCPU         |
| makise (12c/63Gi) | ~25.7Gi / 7 cores          | 32Gi / 16 vCPU         |
| quinn (8c/63Gi)   | ~25.6Gi / 5 cores          | 32Gi / 12 vCPU         |

- k8s side: hephaestus `customNixOSModules.rpcuIaaSCP.hostPartition`
  (kubelet `systemReserved` = host + VM share; `enforceNodeAllocatable: pods`
  hard-caps kubepods) + `machine.slice` CPUWeight so VMs aren't starved.
- nova side: `infrastructure/yaook/nova-placement-reservation.yaml` — CronJob
  holding placement allocations for pseudo-consumers
  `rpcu-k8s-reservation/<host>/<n>` = capacity − VM budget (chunked by
  `max_unit`). Chosen over per-node `reserved_host_memory_mb` because ANY
  `novaComputeConfig` edit evicts every node and there isn't room to evacuate
  lucy. nova-compute leaves non-instance allocations alone (verified).
  `nova-manage placement audit` lists them as orphans — expected; never
  `--delete`. **Keep the budgets in sync with hephaestus.**
- **Order matters**: pod requests must fit the new allocatable BEFORE the
  hephaestus change lands (kubelet re-admits pods on restart).
- N-1: losing makise or quinn reschedules every movable pod; losing lucy does
  NOT fit (CPU) — hardware limit. VM headroom ≈ 40Gi / 10 vCPU fleet-wide.

**VM spreading (server groups).** Nova packs by free RAM, so a cluster's
workers can all land on one hypervisor. The Sveltos `capi-server-groups`
profile (deploymentType Local) renders an ORC `ServerGroup` `capi-<cluster>`
(`soft-anti-affinity`) per Cluster in ns `mgmt`, in the cluster's OWN project
(credentials from its `identityRef` variable — mgmt=openstack,
production/platform=production, test=lab). ClusterClass variable
`workerServerGroup: true` sets `serverGroup.filter.name` on the workers'
OpenStackMachineTemplate. Default false (flipping it rolls every worker) —
enable one Cluster at a time so surges fit the placement budget. A kubeadm CP
would need the group before Sveltos (which waits for the CP) can create it, so
it has its own variable, `controlPlaneServerGroup`, for existing clusters (mgmt).
**mgmt has one VM per hypervisor** (2026-12-26): control plane on lucy, `md-0`
(16 GB) on makise, `md-small` (8 GB) on quinn, so losing any server keeps 2 of 3
members of Vault and kamaji-etcd (production's API). Its workers are replaced
without a surge VM, one after the other, or they would end up on lucy: some mgmt
pods stay Pending for ~5 min during an upgrade. After one, check the hosts with
`openstack server list --all-projects --long`. No nova/yaook config needed (default filters + soft-anti-affinity
weigher). VCPU budgets are 16/16/12 so rollouts can surge.
**Nova spreads by instance count, not free RAM** (nova.yaml
`novaConfig.filter_scheduler`): the default RAM/CPU/disk weighers use absolute
free capacity from the compute-node records (blind to the placement
reservation), so the biggest host (lucy) got every VM until its budget was full
and ran 11/12 cores busy. Now ram/cpu/disk multipliers 0,
`num_instances_weight_multiplier` negative, `soft_anti_affinity_weight_multiplier:
2`, shuffle ties. Since 2026-12-25 `nova-scheduler/rpcu_load.py` (weigher mounted
by `nova-scheduler-policy.yaml`) also counts the PODS on each hypervisor (real
free RAM and idle CPU from Prometheus) and outweighs the instance count, now
`-0.3`. Placement at VM creation only, nothing moves running VMs; no metrics =
no opinion. `NovaDeployment.spec.novaConfig` does NOT reach the
NovaComputeNodes (only `compute.configTemplates[].novaComputeConfig` does) —
safe to edit, no eviction. `kamaji-etcd` now has a PDB (maxUnavailable 1,
`infrastructure/kamaji/etcd-pdb.yaml`): draining a worker with 2 of 3 members
used to break tenant-API quorum.

**Kamaji etcd writes are mostly leader-election Lease renewals** (2026-12-23,
2-min `etcdctl watch` on both datastores: 82-86% of ~11-14 writes/s; real
objects <1/s). Each renewal is an fsync replicated through Ceph, on PM981 disks
that are slow to flush. Controllers renew every `retryPeriod`
(controller-runtime/client-go default **2s**). Tuned: Kyverno
`leaderElectionRetryPeriod: 10s` (all 4 controllers), cilium-operator and OCCM
lease 60s / renew 50s / retry 10s, leader election **off** for the
single-replica crossplane-rbac-manager and trust-manager (neither can change
its retry period). Untunable and left alone: kamaji, kgateway, dragonfly and the
CNPG operator (no retry flag), and the per-cluster CNPG `<cluster>` Leases (the
primary lease protects against split-brain: never touch). For a new controller,
check its Lease renewal rate before adding a 2s renewer. Raising the OSD CPU
request does NOT help (OSDs use ~0.2 cores, below their 300m request, and quinn
has no CPU headroom).

**Per-node yaook agents: editing their spec evicts VMs.** yaook applies ANY
spec drift on a per-node stateful agent by DELETING it
(`StatefulInstancedResource.reconcile`). For NovaComputeNode that's the
eviction (live/cold migrate or evacuate — there is NO "stop in place" mode;
SHUTOFF VMs are cold-migrated too; only SHELVED_OFFLOADED instances are
skipped). NovaComputeNodes are L2-aware, so deleting a node's NeutronOVNAgent
(ANY change to `neutron.yaml` `setup.ovn.controller.*`, incl. `resources`)
raises `maintenance.yaook.cloud/maintenance-required-l2-agent` and evicts
that node's VMs too. Treat `novaComputeConfig`, `compute.resources` and
`setup.ovn.controller.*` as VM-evicting changes.

**OVN router gateways: never pin a router to a chassis.** Until 2026-12-20 the
mgmt, production and ext routers carried a hand-set `options:chassis=makise` on
their NB Logical_Router → OVN treats them as single-chassis L3 gateway routers
(no failover; makise down = those networks offline) and ignores Neutron's
gateway-chassis priorities (northd logs "Bad configuration: distributed gateway
port configured … on L3 gateway router"). Removed; all 5 routers are now normal
HA chassisredirect ports. Layout: lucy = mgmt, platform; makise = production,
ext; quinn = test. Neutron never rebalances (`leastloaded` only at creation) and
each OVN eviction job or per-node refresh pushes the node to the lowest
priority (after the 2027-01-02 refresh all 5 sat on quinn). Since then CronJob
`yaook/ovn-gateway-placement` (`infrastructure/yaook/ovn-gateway-placement.yaml`)
puts them back every 10 min: it resets the Gateway_Chassis priorities per router
(by Neutron name, one NB transaction, ≤0.4s switch-over) to its `LAYOUT`, and
does nothing while any NeutronOVNAgent/NovaComputeNode is not Updated/Enabled or
when a router's nodes don't match the layout. Change the layout there (and
here); run now: `kubectl create job -n yaook --from=cronjob/ovn-gateway-placement
ovn-gw-now`. Check: `ovn-sbctl find Port_Binding type=chassisredirect` (SB).

**In-place per-node refresh WITHOUT evicting VMs** (used for the 3.10.0 images
on 2026-12-20; ~2.5-3.5 min VM network loss per node, VMs never restarted).
Why it works: a NeutronOVNAgent the operator wants to replace sits in deletion
(finalizer) waiting for the node annotation
`l2-lock.maintenance.yaook.cloud/NovaComputeNode` to go away; with
`preventDeletion` that never happens (stand-off = what protects the VMs). The
nova-compute sts depends on that lock, so the operator only recreates it once the
new OVN agent is ready. One node at a time, fewest VMs first; lucy LAST: 0. Pre-pull the new ovs/ovn/neutron/nova-compute images on the node (a throwaway
pod with `nodeName` + one initContainer per image) — keeps the outage short.
Snapshot `ovs-vsctl show` + Interface external_ids from the node's ovsdb pod.

1. If the node is keepalived MASTER (lucy, prio 100): `systemctl stop keepalived`
   there first so both VIPs (172.16.0.254 VM gateway, public VIP) fail over to
   makise instead of vanishing with br-ex.
2. `kubectl patch novacomputenode <n> --type=merge` `spec.imageRef.nova-compute`
   → new tag (operator only FLAGS the sts — TemplatedRecreatingStatefulSet never
   updates in place).
3. `kubectl delete sts nova-compute-<x>` (the node's) — qemu lives in
   `machine.slice`, VMs keep running.
4. `kubectl annotate node <n> l2-lock.maintenance.yaook.cloud/NovaComputeNode-`
   → OVN eviction job moves router gateway LRPs off the node (network only),
   the agent CR finishes deleting, a new one comes up with the new images.
   **ovsdb-server wipes `/run/openvswitch/conf.db` on every start** → all VM
   tap ports vanish here (VM network down) …
5. … until the lock is re-added and the new nova-compute starts: `init_host` →
   `plug_vifs` re-adds every tap (`--may-exist`). Done when the ovsdb pod shows
   all VM taps with `external_ids:ovn-installed="true"`.
6. On the host (`kubectl debug node/<n> --profile=sysadmin`, chroot /host,
   PATH=/run/current-system/sw/bin): `systemctl restart keepalived` (or `start`
   on lucy). br-ex IP comes back by itself (networkd `[Match] Name=br-ex`),
   dnsmasq uses `bind-dynamic`.
   Aftermath: guest K8s nodes go NotReady ~2 min (< 300s, no pod eviction);
   refreshing lucy (mgmt CP VM) takes mgmt + the Kamaji production API down ~4 min
   → controllers lose leader election and CrashLoop a few minutes; mgmt Flux needs
   a `flux reconcile ks` for stale webhook dry-run errors. NovaComputeNodes stay
   flagged `RequiresRecreation` afterwards — expected and harmless.

### yaook BestEffort starvation (recurring)

**When a yaook service misbehaves, check `.status.qosClass` FIRST.** These pods
ship `resources: {}` → BestEffort → cgroup `cpu.weight` 1 → starved on
hyperconverged nodes → probe timeouts → restart loops.

- **OVN control plane** (2026-07-26): starved ovsdb couldn't answer its own
  liveness appctl (20s) → kill loop → NB raft lost quorum → northd flapped 0/1
  → new VMs failed to boot. Tuning raft timers is NOT enough. Fix: `resources` on
  every `setup.ovn` component (`neutron.yaml`), no CPU limits, no mem limit on
  `ovs-vswitchd`. **northd is the symptom, not the cause — check NB raft first:**
  `ovs-appctl -t /run/ovn/ovnnb_db.ctl cluster/status OVN_Northbound`. Rollout:
  the `controller.*` half restarts `ovs-vswitchd` (dataplane blip); do the
  NB/SB/relay/northd half first.
- **PowerDNS/Galera** (2026-07-26): starved Galera → PowerDNS SERVFAIL → `rpcu.lan`
  dead cluster-wide. Fix: `resources` on `powerdns.database`/`.proxy` (`designate.yaml`).
  Editing restarts the single-replica Galera (DNS drops briefly).
- **All DB pods** (2026-07-30): `resources` on mariadb-galera + proxy sidecars in
  all 9 DB sub-sections across 7 CRs (keystone, glance, neutron, nova×4, cinder,
  octavia, designate). Values: galera 200m/512Mi/2Gi; haproxy 50m/192Mi/512Mi;
  service-reload + create-ca-bundle 10m/32Mi/64Mi. No CPU limits.
  Still unfixable: no `resources` for the Galera `ssl-terminator` or
  `priorityClassName` (needs upstream yaook).

### yaook API memory (`mod_wsgi` process counts) — 2026-12-23

yaook's Apache/`mod_wsgi` APIs fork `WSGI_PROCESSES` full Python stacks per pod
(threads=1), and the image default is **10**: ~65Gi for the yaook namespace at
~3 cores, with nova-api at 3.5Gi/pod idling at 50m CPU. Knobs:

- Keystone / Neutron: `api.wsgiProcesses` in the CR (keystone 4; neutron 4 and
  it MUST equal `api_workers`, see neutron.yaml).
- nova-api / nova-metadata / placement: no CRD field, and
  `osapi_compute_workers`/`metadata_workers` do nothing under `mod_wsgi` →
  `infrastructure/yaook/wsgi-processes-policy.yaml` (MutatingAdmissionPolicy on
  pod CREATE, operator never sees it). Memory limits stay sized for 10 processes
  so a policy failure (failurePolicy Ignore) is fat pods, not an OOM loop.
- nova-scheduler / nova-conductor: `novaConfig.{scheduler,conductor}.workers`
  (2; safe, `novaConfig` does not reach NovaComputeNodes).
- Not tunable here: the per-pod traefik `ssl-terminator` sidecars (~100Mi each)
  and the operators themselves (nova-compute/neutron-ovn operators ~1.5Gi).
  `neutron-ovn-metadata-agent` (~940Mi of a 1Gi limit) lives under
  `setup.ovn.controller.*` → editing it EVICTS VMs.

Verify a change: `kubectl -n yaook exec <pod> -c <ctr> -- ps -eo rss,args` and
count the `(wsgi:...)` processes.

### Monitoring

- **kubelet metricRelabelings are PER-ENDPOINT.** The kubelet SM scrapes
  `/metrics`, `/metrics/cadvisor`, `/metrics/probes` — separate chart lists
  (`metricRelabelings`/`cAdvisorMetricRelabelings`/`probesMetricRelabelings`). A
  rule in the wrong list fires silently on nothing. Setting a list REPLACES the
  chart defaults wholesale (reproduce the 7 cAdvisor rules above an `additions`
  marker). Verify with `count by (metrics_path) ({job="kubelet"})`. When dropping
  a metric, disable dependent rule groups.
- **yaook ServiceMonitors invisible by default** (openstack): 92 SMs carry no
  `release: kube-prometheus-stack`. `clusters/openstack/monitoring.yaml` uses a
  `NotIn` `serviceMonitorSelector` (allow-by-default — re-check cardinality when
  adding operators). Cross-namespace `tlsConfig` secrets work (resolved from the
  SM's own ns). Two upstream bugs: the OVN PodMonitor names wrong ports; the
  `ovsdb`/`ovn_relay` SMs point at the ssl-terminator (only real OVS metrics are
  `socket_up`/`flow_limit`). No `openstack_*` without the exporter.
- **Prometheus OOM was cardinality, not tuning** (mgmt, 2026-07-26). 313k head
  series, apiserver 82%. Dropped 9 histogram families + inert metrics → ~108k
  (−65%); kept `apiserver_request_total`; disabled dependent SLO rule groups. Add
  `GOMEMLIMIT` (~80% of limit — a hard limit alone is an OOM cliff) + bound
  `remoteWrite maxShards`. 6h local retention (Prometheus is a shipper). Separately,
  `mimir-ingester-0` CrashLoop was DISK (stale 2Gi PVC vs 5Gi template — expand
  IN PLACE, do NOT raise the immutable `volumeClaimTemplates`/chart value). Mimir
  chart 6.x silently enabled Kafka/ingest-storage — disable BOTH
  `kafka.enabled: false` + `mimir.structuredConfig.ingest_storage.enabled: false`.
- **Mimir compactor scratch is local, not Ceph** (mgmt, 2026-12). The chart value
  said 10Gi but the live PVC had stayed at 2Gi, so every 12h merge failed with
  `no space left on device` and restarted from the S3 download: ~450 GB/day of
  writes, in ~50 MB/s bursts on the OSDs that also carry the Kamaji etcds. Now
  `compactor.persistentVolume.enabled: false`. Toggling it changes the immutable
  `volumeClaimTemplates`: delete the StatefulSet with `--cascade=orphan` right
  before the HelmRelease upgrade, which recreates it. Check:
  `kubectl -n monitoring logs mimir-compactor-0 | grep 'compaction job'`.
- **Mimir storage MUST be S3, not filesystem** (mgmt, 2026-08). The ingester PVC
  grew unbounded (47.8 GB / 91% of a 50Gi vol, +~3 GB/day) with 355 uncompacted
  `level:1` blocks back 34 days despite a 72h `compactor_blocks_retention_period`.
  ROOT CAUSE: `common.storage.backend: filesystem` is NOT a shared object store.
  The mimir-distributed chart runs ingester/compactor/store-gateway as SEPARATE
  pods, each with its OWN PVC, so the ingester ships blocks to a `/data/blocks`
  only IT can see. The compactor (own empty PVC) logs `discovered users from
bucket users=0` every cycle → never compacts level-1→N, never writes
  `bucket-index.json.gz`, never creates `deletion-mark.json`, never applies
  retention. Store-gateway loads 0 blocks → any query older than the 13h ingester
  head silently returns nothing. Tuning retention/PVC size does NOT fix it (growth
  just slows). Fix: point `common.storage` at Ceph S3 (`s3.rpcu.vpn`, bucket
  `mimir` via the OBC on openstack) so all components share ONE bucket; then
  compaction + retention work and the ingester PVC drops to head+WAL (~2-3 GiB,
  now 10Gi). Diagnose live: `kubectl debug <ingester> --image=busybox --target=…
--custom={runAsUser:0}` then `du -sh /proc/1/root/data/*` (distroless — no
  shell/df/du in the container); check compactor logs for `users=0`. TLS to the
  RGW gateway is `insecure: false` + `http.insecure_skip_verify: true` (HTTPS,
  skip verify), NOT `insecure: true` (which means PLAINTEXT http and fails on
  443); also `dualstack_enabled: false` + `bucket_lookup_type: path` for Ceph.
  Shrinking the ingester PVC (50Gi→10Gi) needs a StatefulSet recreate
  (`--cascade=orphan` + delete pod + delete PVC) — volumeClaimTemplates are
  immutable and CSI can't shrink; the discarded data is just WAL/head, replayed
  from remote*write. GITOPS ORDER: seed Vault `secrets-mgmt/mimir` + the `mimir`
  policy BEFORE Flux reconciles, or the pods crash on the missing `${AWS*\*}` env.
- **KSM customResourceState for Flux CRDs**: `gotk_resource_info`
  (`ready`/`suspended`/`revision`). Flux CRD RBAC under top-level
  `kube-state-metrics.rbac.extraRules` (the nested `customResourceState.rbac` is
  silently ignored by some chart versions). Powers the fluxcd dashboard +
  `FluxResourceNotReady`.
- **monitoring-gated ServiceMonitors** (Aug 2026): `ServiceMonitor` is a
  Prometheus Operator CRD shipped ONLY by the `monitoring` add-on
  (kube-prometheus-stack). Any base that emits a SM and is delivered to workload
  clusters WITHOUT monitoring hard-fails the apply on `no matches for kind
"ServiceMonitor"`. Rule: **a base must NEVER emit a SM unconditionally if it
  reaches monitoring-less clusters.** Two offenders were fixed:
  - **flux SM**: split out of `infrastructure/fluxcd/operator` (pushed to EVERY
    workload cluster by the mandatory `flux-instance` spine) into
    `infrastructure/fluxcd/monitoring`. Delivered only where the CRD exists:
    mgmt/openstack `flux-operator.yaml` add a `flux-metrics` Kustomization
    (`dependsOn: monitoring`); the `monitoring` Sveltos profile pushes a
    `flux-metrics` Flux Kustomization to opt-in workload clusters.
  - **cert-manager SM** (rearchitected Aug 2026): the chart SM is now OFF
    **everywhere and unconditionally** (`prometheus.servicemonitor.enabled: false`
    in the base, no per-cluster re-enable patches). The cert-manager ServiceMonitor
    is instead a **standalone manifest owned by the monitoring add-on**
    (`infrastructure/monitoring/cert-manager-servicemonitor.yaml`, ns `monitoring`,
    label `release: kube-prometheus-stack`, `namespaceSelector: [cert-manager]`,
    targeting the cert-manager metrics Service — a faithful reproduction of the
    chart SM, verified live against v1.21.1). WHY THE REWRITE: the earlier
    "default OFF + re-enable via a templated `cert-manager-install` patch gated on
    the `sveltos.argus.rpcu.io/monitoring` label" scheme DEADLOCKED any cluster
    opting into BOTH add-ons (e.g. `lab`): cert-manager rendered the SM →
    HelmRelease install failed on the missing ServiceMonitor CRD → cert-manager
    never Ready; and the `monitoring` profile `dependsOn: cert-manager`, so the
    add-on that ships the CRD waited on the add-on that needed it → permanent
    `no matches for kind "ServiceMonitor"`. Two coupled fixes: (1) the monitoring
    add-on OWNS the SM (the component shipping the CRD can never race itself);
    (2) **removed `cert-manager` from the `monitoring` Sveltos profile
    `dependsOn`** — the `root-mgmt` CA templateResourceRef reads a STATIC mgmt-side
    Secret (created at bootstrap, not gated on the workload cert-manager add-on),
    and kube-prometheus-stack installs its CRDs via `install/upgrade.crds:
CreateReplace` with no cert-manager dependency (self-signed webhook certs), so
    the edge was never needed. `test` (monitoring disabled) was unaffected
    throughout; `lab`/`production` (both add-ons) now converge.
- **cert-manager monitoring** (Aug 2026): `prometheus.enabled: true` alone only
  adds scrape annotations (NOT honoured) + exposes the metrics Service. The
  scraping ServiceMonitor is owned by the monitoring add-on (see
  "monitoring-gated ServiceMonitors" above), NOT the cert-manager chart.
  Metrics: `certmanager_certificate_expiration_timestamp_seconds`,
  `_not_before_timestamp_seconds` (for %-lifetime), `_ready_status`. Expiry alerts
  use %-of-lifetime (10%/20%), not fixed days (avoids false alerts on 72h certs).
- **kube-apiserver CPU is TLS-handshake bound, not request volume** (openstack).
  ~2 cores/apiserver at 2-3 inflight requests: per-connection RSA-2048 handshakes
  - baremetal contention. Fix: ECDSA-P256 keys — baremetal via **hephaestus**
    `kubeadm-bootstrap.nix`; CAPI clusters via `-control-plane-v3`. Only affects
    certs at init/renewal. Caveat: cumulative counters are per-apiserver-process;
    `--raw /metrics` is LB'd across replicas, so counter-rate subtraction across
    scrapes is garbage — use gauges, or pin to one instance.
- **Grafana ALERT rules MUST NOT use `$cluster`** (2026-08-01). It's a
  dashboard-only variable; in an alert query it stays literal → 0 series → NoData
  → suppressed by `noDataState: OK`, so the alert silently never fires (CR shows
  `ApplySuccessful`; the tell is `alerts[].state: Normal (NoData)` via
  `/api/prometheus/grafana/api/v1/rules`). Keep `cluster` as an OUTPUT label via
  `by (cluster, ...)`. Only `rules-flux.yaml` had this bug.

### Resilience & sizing

- **Node resilience** (2026-07-26): the repo had NO `MachineHealthCheck`, so
  unreachable nodes stranded StatefulSet Pods (`Terminating` forever, at-most-one
  semantics — Prometheus/Mimir/Vault/kamaji-etcd all wedged). All 4 ClusterClasses
  now define `healthCheck` (kubeadm CPs 600s / `1`; workers: silent for 10 min AND
  older than 24h, one at a time, so a VM that never comes up is never rebuilt in a
  loop; reasons in `clusterclass.yaml`). Longer hypervisor work: annotate its
  Machines `cluster.x-k8s.io/skip-remediation`. `-v2` templates add
  kubelet `--kube-reserved`/`--system-reserved`/eviction thresholds (defaults let
  Pods commit 100% + eviction too tight to beat the OOM killer). Uneven VM packing
  is historical placement (makise had 0 VMs); do NOT "fix" via `novaComputeConfig`.
- **Weekly volume trim** — `infrastructure/volume-trim/`, on mgmt + openstack
  (`clusters/<c>/volume-trim.yaml`) and every workload cluster with Cinder
  (Sveltos `volume-trim`). Ceph keeps the blocks of deleted files until an
  `fstrim`: on 2026-12-25 Jellyfin's 40Gi cache held 0.2 GB and used 39 GB, ~150 GB
  in all clusters. DaemonSet `kube-system/volume-trim`, privileged, runs the host's
  fstrim on each CSI ext4/xfs mount, one at a time in 256 MiB steps (a whole volume at
  once slows Ceph enough to break leader elections), Sundays 06:00-12:00 UTC (slot =
  hash of the node name). Volumes no pod mounts are not trimmed. Now:
  `kubectl -n kube-system exec <pod> -- sh /scripts/trim.sh now`.
- **Pod priorities** — `infrastructure/priorities/` (mgmt: `clusters/mgmt/priorities.yaml`;
  workload clusters: Sveltos `priorities`). `rpcu-platform` (1000000) for what other
  apps depend on, default 0 for apps, `rpcu-low` (-1000) for dev/test. Assigned at pod
  CREATE by a `MutatingAdmissionPolicy`, by namespace or label: add a namespace there,
  not a field in each chart. Running pods get it at their next restart.
- **Ballast (request right-sizing)** — `infrastructure/ballast/`, on mgmt + openstack
  (`clusters/<c>/ballast.yaml`) and opt-in workload clusters (Sveltos `ballast`,
  label `sveltos.argus.rpcu.io/ballast`; production). Reads metrics.k8s.io
  (prometheus-adapter), mode `apply` (sizes pods at CREATE once a profile has 24h of
  samples; in-place resize dry-run). `enrollment-policy.yaml` (MutatingAdmissionPolicy)
  enrolls controller-owned pods and stamps identity `ballast.rpcu.io/workload=<ns>--<workload>`;
  it SKIPS pods with a CPU limit (Ballast never removes one and could set request >
  limit), CNPG instances, Kamaji tenant control planes (label `kamaji.clastix.io/name`,
  any namespace — production's TCP runs in ns `mgmt`), and kube-system/flux-system/rook-ceph/yaook/kamaji-tenants/
  vault/monitoring. Manifest requests stay as the fallback; don't remove them. Webhook
  post-rendered to `failurePolicy: Ignore`. Kill switch: ConfigMap
  `ballast-kill-switch` in ballast-system. Platform has no metrics.k8s.io yet.
  **Requests only** (2026-11-08): `defaultClusterResourcePolicy.metrics` overridden without
  the `field: limit` entries — Ballast never sets memory/ephemeral-storage limits, manifest
  limits (or none) stay authoritative. Pods created before keep Ballast's old limits until
  recreated.
  **Opt-out = pod label `ballast.tightlinesoftware.com/mode: measure`** (enrollment
  keeps an existing mode label; Ballast then measures but never sizes). Used for
  near-idle Go pods whose startup peak exceeds idle usage — Ballast's memory limit
  (idle p99 × 1.2, ~15Mi) makes them thrash on page faults without an OOM kill, and a
  0–2m CPU request starves startup past the liveness probe: descheduler, external-dns
  (both containers), Kamaji controller (26.10.x OOMKilled at 152–213Mi; chart has no
  podLabels, so added by post-render). Also for the Kyverno reports-controller (its real ~0.9-core
  request fits no production node).
- **Crossplane MRD activation (mgmt)**: the `default` MRAP is managed in
  `clusters/mgmt/crossplane/activation-policy.yaml` (explicit kind list). The chart's
  `provider.defaultActivations` is useless after install (`core init` only creates
  the MRAP, ignoring AlreadyExists), and the values file is shared with openstack.
  Active MRDs can't be deactivated: add a kind to the list BEFORE creating its first
  object. The ~420 unused provider-openstack/provider-vault kinds activated by the old
  `"*"` were removed by hand on 2026-12-23 (MRD + CRD, same procedure as openstack below);
  provider-zitadel has no SafeStart, so its MRDs stay Active. The Vault OIDC jwt kinds
  had been missed in the list (active only thanks to the old `"*"`) and were added first.
- **Crossplane MRD activation (openstack)**: same pattern in
  `clusters/openstack/crossplane/activation-policy.yaml` (17 provider-openstack `.m.` kinds +
  `*.zitadel.didactiklabs.io`; provider-zitadel has no SafeStart so all its MRDs stay
  Active anyway). The ~170 unused provider-openstack MRDs (incl. the whole cluster-scoped
  `*.openstack.crossplane.io` API, 0 objects) were removed by hand 2026-12-23: delete the
  MRD and its CRD (the CRD is owned by the ProviderRevision too, so deleting only the MRD
  leaves it); the ProviderRevision recreates the MRD `Inactive` without a CRD. Cuts
  kube-apiserver memory on the hypervisors. Add a kind BEFORE creating its first object.
- **mgmt is registered twice in Sveltos** — the self-managed CAPI Cluster `mgmt/mgmt`
  and the chart's SveltosCluster `mgmt/mgmt` (registerMgmtClusterJob), both `type=mgmt`.
  Any selector that can match mgmt must also require `cluster.x-k8s.io/cluster-name`
  (Exists), or it deploys everything twice and the two ClusterSummaries fight
  (drift, `resourcesChanged`). Anything that deploys Crossplane/Vault objects to mgmt
  uses `stopMatchingBehavior: LeavePolicies` so a selector change can't withdraw them.
- **Sveltos agent sizing**: the per-cluster `sveltos-agent-*` / `drift-detection-*`
  Deployments (projectsveltos, agents run in mgmt) are generated by classifier /
  addon-controller. Size them via `classifierManager.agentPatchConfigMap.data` and
  `addonController.driftDetectionManagerPatchConfigMap.data` in
  `infrastructure/sveltos/helmrelease.yaml` (JSON6902 on containers/0/resources).
- **Crossplane `DeploymentRuntimeConfig` is `pkg.crossplane.io/v1beta1`, not `v1`**
  (only `Provider`/`ClusterProviderConfig` are `v1`). `v1` fails the server
  dry-run and cascades crossplane-zitadel → crossplane-resources →
  grafana-alerting + chihiro to `Ready=False`.
- **Fleet sizing policy** (all clusters, last full pass 2026-09-28): mem request
  ≈ 72h P95, mem limit ≈ 2× 72h max (≥1.25× max), **CPU request-only (no
  limit)** — from 72h Mimir history. Exceptions: rabbitmq keeps CPU limits (yaook
  maps them to Erlang schedulers), Dragonfly keeps CPU+mem limits (threads /
  maxmemory derive from them), flux keeps mem limits (tmpfs), Galera 50m CPU
  floor, OVN raft members CPU floors (NB/SB 100m, relay/northd 50m). Several
  charts silently dropped invented keys (cert-manager, ESO, OCCM, cinder-csi,
  csi-driver-nfs, capi-operator) → pods ran BestEffort; always check with
  `helm template` that `resources` reach the pod. The per-node yaook agents
  (NovaComputeNode, NeutronOVNAgent = `setup.ovn.controller.*`) are NOT sized
  by this policy — see "Hypervisor partition". Crossplane
  providers get resources via a `DeploymentRuntimeConfig` + `runtimeConfigRef`
  (vault 448Mi/896Mi/40m, openstack 384/768/40m, zitadel 256/640/30m, random
  128/256/20m). KSM under the hyphenated `kube-state-metrics:` key. kgateway
  top-level `resources`. sveltos per-controller (agents/driftDetectionManager not
  tunable in 1.12.7). Not editable here: kube-apiserver/etcd static pods, Kamaji
  tenant CPs.

### CAPI VM sizing (2026-09-28 incidents)

- **30 GB root disks → DiskPressure.** Worker OS + images ≈ 21 GB; kubelet
  evicts below 10% free. A rollout (every image pulled at once onto fresh
  nodes) pushed production over → evictions incl. the platform/test Kamaji
  tenant control planes (hosted on production). `cis-xlarge-60` (3c/16G/60G)
  backed production + mgmt workers until `cis-xlarge-100` (3c/16G/100G,
  2026-12-23: production workers were down to ~15 GB free, and kamaji-etcd is
  to move onto the workers' local disk). New flavor, never edit one: nova
  flavors are immutable. Root disks are thin qcow2 on the hypervisors' `/var`
  (343 GB each); placement DISK_GB uses `disk_allocation_ratio` 1.5.
- **mgmt control plane needs 16 GB (`large-16`).** On `large` (8 GB) the
  apiserver (~5 GB with the crossplane CRDs) OOM-thrashed the guest during a
  worker rollout (~100 MB free, 740 major faults/s) → mgmt AND production APIs
  down. Recovered by nova hard reboot, then KCP roll to `large-16`. Pause worker
  rollouts (`cluster.x-k8s.io/paused` on the MachineDeployment) while the CP is
  sick.
- **CP template edits don't roll the KCP by themselves.** The topology
  controller patched the CP OpenStackMachineTemplate IN PLACE (same name) for a
  `controlPlaneFlavor` change; KCP judges machines by template reference, saw
  them "up to date" and never rolled. Force it with
  `topology.controlPlane.rollout.after` in the Cluster (clusters/mgmt/clusters/
  mgmt.yaml). KCP doesn't requeue for that timestamp — it acts on its next
  reconcile (≤ resync), so set a time in the past or touch the KCP.
- **Tenant apiservers on a busy host crashloop** on Kamaji's default probes
  (1s/3×10s startup); `-v10`/`-external-v4` relax them (`-v11`/`-external-v5`
  add CPU/memory headroom; `-v12`/`-external-v6` add 60s/40s/5s
  controller-manager + scheduler leader-election leases; `-v13`/`-external-v7`
  raise the scheduler memory limit to 512Mi; current `-v15`/`-external-v9` lower the
  apiserver CPU request to 400m, see the template headers). **The CAPI Kamaji
  provider drops `deployment.probes` unless `apiServer`/`controllerManager`/
  `scheduler` `probes` are ALL set too** (`-v9`/`-external-v3` only set the
  deployment ones → TCP `probes: nil` → 1s/3× defaults → single tenant
  apiserver SIGKILLed on any VM steal spike → Cilium ICMP-rejects the LB
  NodePort → every workload-cluster controller exits on `no route to host`).
  Check the TCP, not the KCP.
- **KCP instability = kamaji-etcd latency, not the KCPs** (2026-10-22). Tenant
  apiservers barely restarted; controller-manager/scheduler exited ~1/h on
  `leaderelection lost` (15s/10s defaults) whenever mgmt kamaji-etcd stalled
  (~8000 applies >100ms/h, 14 elections/h, slow fdatasync on Cinder/Ceph, all 3
  members on one worker VM on lucy at ~91% host CPU). The single-replica
  production CP (a tenant on mgmt) then failed `/livez` (etcd check), production
  Kamaji crashlooped on `10.108.0.1:443 connection refused`, and the
  platform/test tenants lost leases too. Fix: etcd timings + spread
  (infrastructure/kamaji/values.yaml) and longer leases (`-v12`/`-external-v6`).
  Production CP replicas deliberately left at 1 (user decision: resources).
  Elections went to 0 but apply p99 stayed 3-6s (lucy at 11.7/12 cores, Ceph
  OSD latency fine) → etcd CPU request 150m→500m on mgmt (atlas sets 250m on
  production: `r5frw` has <400m of requests free for its 2 members).
  Diagnose: `kubectl -n kamaji-system logs kamaji-etcd-N --since=1h | grep -c 'took too long'`.
- **Rollouts pile pods onto the first new node** → descheduler (see
  infrastructure/descheduler).

### Kamaji

- **kamaji-etcd daily snapshot** (`infrastructure/kamaji/etcd-snapshot.yaml`,
  03:17 UTC, newest 7 on PVC `kamaji-etcd-snapshots`, CephFS). Last resort
  only — for logical damage that 3 replicas copy faithfully. ~250 MB, ~5 s.
  Restore (quorum lost / bad data): scale the tenant control planes down,
  `kubectl -n kamaji-system scale sts kamaji-etcd --replicas=0`, for each
  member run `etcdutl snapshot restore <file> --name kamaji-etcd-N
--initial-cluster <same 3 peer URLs as the sts> --initial-cluster-token
kamaji --data-dir /var/run/etcd` into its (emptied) PVC from a helper pod,
  scale back to 3, then the tenant control planes.
- **kamaji-etcd: 3 members on 3 nodes** (2026-12-23). Both clusters had 2
  workers, so 2 of 3 members shared a node and losing it lost quorum for every
  tenant control plane. production has a third, 8 GB worker (`worker-large`, on
  makise; it replaced a tainted etcd-only node on 2026-12-26; keep the three on
  three hypervisors); mgmt uses its kubeadm control-plane VM as the 3rd
  node (etcd tolerates the control-plane taint). Data stays on Cinder/Ceph
  ON PURPOSE: a dead node or hypervisor then costs availability, never data
  (see "kamaji-etcd on local disk (DRAFT)" for why local disk was parked).

- **Top-level `etcd:`/`datastore:`/`gatewayAPI:` in `infrastructure/kamaji/values.yaml`
  did nothing** (fixed 2026-08-09). The kamaji chart's only etcd-related
  top-level key is the `kamaji-etcd:` subchart; Helm ignores unknown top-level
  keys without warning, so `etcd.persistence.storageClassName:
csi-cinder-sc-delete` never rendered (the etcd PVCs land on Cinder only because
  it is the cluster-default SC on both clusters) and `datastore.enabled/name`
  only worked because the chart's own defaults already say `enabled: true` /
  `name: default`. Verify a key exists before trusting it.
- **`DataStore/default` finalizer deadlock** (production, 2026-08-09). Tearing
  the kamaji HelmRelease down can delete the kamaji controller while
  `DataStore/default` still holds kamaji's finalizer → the object hangs in
  `Terminating` with nothing left to clear it. A later install then **adopts**
  the terminating object (matching `meta.helm.sh/release-name`) instead of
  creating a fresh one; the moment the new controller boots and drops the
  finalizer the object is GC'd, and Helm's `--wait` fails with
  `timeout waiting for: [DataStore/default status: 'NotFound']`. Break-glass:
  `kubectl patch datastore default --type=merge -p '{"metadata":{"finalizers":null}}'`.
- **A failed kamaji install used to stall forever.** `spec.install.remediation`
  was unset → `retries: 0` → `Stalled`/`RetriesExceeded` with
  `terminal error: ... cannot remediate failed release`, recoverable only by a
  human `flux reconcile helmrelease kamaji --force`. `helmrelease.yaml` now sets
  `install`/`upgrade` `remediation.retries: 3` + `timeout: 10m`.
  `install.remediation` only fires when no release is deployed yet (fresh
  bootstrap), so it cannot uninstall a healthy mgmt kamaji.

---

## 9. Summary

Production-grade GitOps repo: declarative infra (YAML/Helm) reconciled by Flux;
multi-cluster (mgmt + openstack baremetal + Sveltos-driven workload); Cilium,
Rook/Ceph, kgateway, cert-manager, OpenStack via Yaook, CAPI/CAPO; NixOS dev
env; pre-commit quality gates; 1-minute Git sync.

**Repository**: <https://github.com/RPCU/argus.git> · **Branch**: main ·
**Clusters**: openstack (baremetal), mgmt (CAPI management).

---

**Last Updated**: 2027-01-02 — **root-rpcu replaced** (its private key was in public git): new `rpcu-vpn-ca` (name-constrained, gateway, the only RPCU CA trusted outside openstack; countersigned by the old root during the switch) and `rpcu-yaook-ca` (OpenStack-internal, trusted, not yet issuing); mgmt holds public certs only (`rpcu-ca-public`). Remaining step and traps: "RPCU CAs" in §8. Cleanups: orphan `hephaestus-ci-v2` app-cred deleted, stuck `cloud-controller-member` (openstack, deleting since 2026-06, Keystone refuses to delete `member`) released, two mgmt RoleAssignments stuck on `external-create-pending` adopted. Earlier the same day: **Renovate batch**: kube-prometheus-stack 97.3.1, mimir 6.2.4, kro 0.11.0, flux-operator 0.66.0, Kamaji 26.12.5-edge (CRDs refreshed by hand), provider-openstack v0.15.0, alpine/k8s 1.38.0. v0.15 now diffs app-credential `roles` against Keystone (implied `reader` included) and refuses the replace: list implied roles. `network-default` MTU set to the real 1284 (was 1342 = `ml2.path_mtu`, refused by neutron). `hephaestus-ci-v2` app-cred is an orphan (removed from git 2026-10-04, prune off), still live. Earlier: 2026-12-31 — **Zitadel emails really verified**: GitHub IdP scope `user:email`, `setEmailVerified` action emptied (it marked hand-typed addresses verified; atlas' Ente code page trusts `email_verified`). Prior: 2026-12-25 — **kro add-on** (`infrastructure/kro`, Sveltos `kro`, production only) for atlas' per-user Actual servers; internal ExternalDNS also reads ListenerSets; OIDC users cannot write the kro APIs. Prior: Ceph 21.2.2, with new aes256k keys for its daemons (clients keep aes) and the PG target pinned at 100. Prior: Ceph 19.2.8; OSD upgrades go one at a time, only with every PG clean, and no longer stop at the single-copy media pool. Prior: kamaji-etcd 3.7.5 on mgmt and production (`kamaji-etcd.image.tag`, ahead of the chart default; the snapshot tool uses the same version). Prior: Removed provider-random (unused, its package is gone from the registry). Prior: **Slower leader locks** (each Lease renewal is an etcd write flushed to disk): 60s lease / 10s renewals for Flux, kgateway, CAPI core/bootstrap/CAPO/operator, Cinder and NFS CSI sidecars, snapshot-controller; no lock at all for the single-copy Crossplane, ORC, dike, Dragonfly operator and vault-unseal-controller (`maxSurge: 0` instead: do not scale them past 1). After a crash a new copy can wait up to 60s for the lock. Prior: **Renovate tracks plain `image:` lines** (Ceph, dike, Vault backup, busybox...): the pattern ended in `$` and only matched the last line of a file; it also refreshes its own open PRs again (bot address). Prior: **Smaller OpenStack database caches** (`query_cache_size: 0M`, never used; `innodb_buffer_pool_size: 256M`, data is under 110 MB). When a DB pod stops, its preStop waits up to 570s for clients that are already cut off: `mariadb-admin shutdown` in the pod skips it (30s instead of 4 min). Prior: **Two S3 gateways** on different hosts (`cephobjectstore.yaml`). Prior: **Vault: one member per node** (control plane node included). Prior: **Dead workers are replaced, without loops** (ClusterClass `healthCheck`). Prior: **API server requests** (`-v15`/`-external-v9`). Prior: **Pod priorities** (`infrastructure/priorities`). Prior: **Nova placement sees the pods** (`nova-scheduler-policy.yaml`). Prior: **Platform cluster on 2 workers** (was 3; OpenSearch removed in hestia). Prior: **Single-copy CephFS storage** (`ceph-cephfs-single`). Prior: **Weekly volume trim** (`volume-trim`). Prior (2026-12-24): **Nightly off-site Vault backup**. Prior: **Backup alerts** (`rules-backups.yaml`: failing, missed, database, controller down). Prior: **Mimir compactor scratch on local disk** (its 2Gi Ceph PVC was too small: merges failed and retried forever, ~450 GB/day of writes). Earlier the same day: **Kamaji control plane templates v14 / external-v8**: apiserver memory limit `6Gi`, not `6144Mi`; the non-canonical form made the topology controller and the Kamaji provider overwrite each other ~2x/s per cluster since 2026-10-21 (~1 core of mgmt kube-apiserver). Earlier the same day: **Horizon fast YAML parser** (policy load 3.4s → 0.4s per worker). Earlier the same day: **Horizon RPCU theme**, then its Material 3 layer (`infrastructure/yaook/horizon-branding/`). Earlier: 2026-12-23 — **mgmt Crossplane cleanup** (jwt Vault kinds added to the MRAP; ~420 unused MRDs/CRDs removed by hand). Earlier the same day: **yaook APIs on 1 replica** (nova-api, placement, nova-metadata, neutron-api, glance-api, horizon; keystone stays 2). Earlier the same day: **openstack Crossplane MRAP** (only the 17 provider-openstack kinds in use; ~170 unused MRDs/CRDs removed by hand). Earlier the same day: **fewer etcd Lease writes** (Kyverno/cilium-operator/OCCM renew every 10s; crossplane-rbac-manager and trust-manager without leader election). Earlier the same day: **production control plane: 2 replicas** (one pod meant every mgmt worker drain took production's API down). Earlier the same day: **kamaji-etcd required one-member-per-node** (tolerates the control-plane and `rpcu.io/etcd` taints). Earlier the same day: **production `etcd` node** (dedicated tainted 3rd node for kamaji-etcd). Earlier the same day: **kamaji-etcd daily snapshot** (CephFS PVC, keep 7). Earlier the same day: **mgmt workers on `cis-xlarge-100`** (worker roll, maxSurge 1). Earlier the same day: **Flavor `cis-xlarge-100`** (3c/16G/100G) for the mgmt/production workers. Earlier the same day: **yaook API memory trimmed**: `mod_wsgi` processes 10 → 4 (keystone via `wsgiProcesses`; nova-api/placement via the new `wsgi-processes-policy.yaml` MutatingAdmissionPolicy, nova-metadata → 2), nova scheduler/conductor workers 4 → 2, memory requests lowered to match. Earlier the same day: **Keystone OIDC passphrase generated once** (`refreshPolicy: CreatedOnce`; the hourly refresh broke Horizon's Zitadel login with 400s whenever the keystone-api pods were started in different hours). Earlier: 2026-12-22 — **Vault OIDC login** (Zitadel, `rpcu-admin` → `oidc-admin`). Earlier the same day: **Zitadel `vault` Oidc client** on mgmt (step 1 of Vault OIDC login). — Prior: 2026-12-20 — **yaook operators 3.6.0 → 3.10.0, one minor at a time** (3.8 made `OctaviaDeployment.spec.logging` required; 3.9 needs `wsgiProcesses` = `api_workers`). Hypervisor pods were NOT restarted by the operators (frozen/flagged). Hypervisor pods stay frozen (flagged `RequiresRecreation`, `preventDeletion` blocks eviction); documented the orphan cinder-operator 1.2.0. — Prior: 2026-12-06 — **capi-janitor RBAC: `clusters.cluster.x-k8s.io` get/list/watch**. Upstream (cda848a, built into `:latest`) watches CAPI Clusters; the mgmt 1.37.2 worker roll pulled that image (`IfNotPresent`, old nodes had an older cache) and the janitor crash-looped on a forbidden list. Earlier: 2026-12-05 — **mgmt on Kubernetes v1.37.2** (`hephaestus-kaas-2-26.05-v1.37.2`; all three clusters now on 1.37.2, test left alone), together with Vault 2.2.2 (#943, OnDelete: the worker roll restarts the pods, auto-unsealed). Earlier the same day: **production on Kubernetes v1.37.2**. No hypervisor had a 16Gi/3 vCPU surge slot (8Gi of VM budget left on each host; real MemAvailable makise 14Gi, quinn 10.6Gi), so lucy's placement reservation was shrunk by one cis-xlarge-60 for the roll and restored after. Earlier the same day: **platform on Kubernetes v1.37.2** (`hephaestus-kaas-2-26.05-v1.37.2`, canary before production and mgmt). Hypervisor headroom for worker surges is makise only (lucy full on vCPU, quinn on RAM, counting the placement reservations), so rolls stay at maxSurge 1. Earlier the same day: **OpenStack API routes: 120s timeouts on `httproute-nova` / `httproute-cinder`** (kgateway default 15s). A 504 on a slow volume attach after Nova had already written the BDM left stale `block_device_mapping` rows (no libvirt disk, Cinder `available`) that made every later attach fail with "already attached"; fixed by soft-deleting the rows in the cell1 DB. Earlier the same day: **Nova `preventDeletion: true` restored** (`infrastructure/yaook/disruptionbudget.yaml`): it had been flipped to `false`, so on 2026-11-08 the operator auto-deleted makise's NovaComputeNode; the eviction could never finish (NoValidHost: lucy/quinn VM budgets full) and makise stayed disabled for a month, overloading lucy. Earlier the same day: **Kamaji 26.11.6-edge** with `gatewayAPI.enabled: true` (Gateway API is opt-in since 26.10.4-edge) and a forced `kamaji-crds` refresh on mgmt + production (both still ran their first-install CRDs). Earlier the same day: **kgateway 2.5.2** (CRDs + controller in one change; Renovate now groups `kgateway`/`kgateway-crds`). 2.5 drops `HTTPListenerPolicy` (migrated to `ListenerPolicy` first) and negotiates HTTP/2 via ALPN to BackendTLSPolicy backends without `appProtocol` (yaook APIs, Ceph S3). Gateway API CRDs v1.7.0 no longer serve `XListenerSet`: a kgateway 2.4.5 controller started before that bump kept watching it and stayed NotReady until restarted. Earlier the same day: **kgateway `HTTPListenerPolicy` → `ListenerPolicy`** (`infrastructure/kgateway/listenerpolicy.yaml` + the Sveltos workload template and delete patch in `clusterprofiles/gateway-api.yaml`; same settings under `spec.default.httpSettings`). Required before kgateway 2.5, which deletes the `HTTPListenerPolicy` CRD and every object of that kind. Earlier: 2026-11-08 — **Ballast requests only** (no more limits from idle p99 × 1.2; they OOMKilled Jellyfin transcodes and Kamaji 26.10). Earlier the same day: **Post-upgrade crash loops fixed**: Kamaji 26.10.x lists HTTPRoutes/GRPCRoutes the chart's ClusterRole does not grant (`infrastructure/kamaji/rbac-gateway-routes.yaml`, caches never synced → exit, mgmt + production); descheduler, external-dns, the Kamaji controller and the Kyverno reports-controller opted out of Ballast sizing (`mode: measure`, see Ballast in §8). Earlier: 2026-10-30 — **Ballast skips Kamaji tenant control planes** (`kamaji.clastix.io/name` label): production's TCP pods (ns `mgmt` on mgmt, not excluded) were enrolled; Ballast cut kube-apiserver's 6Gi limit to ~3Gi (OOMKilled 10-29) and gave konnectivity-server a ~7-13MB ephemeral-storage limit (pod evicted every 1-2 days), each time a full production control-plane outage. Earlier: 2026-10-29 — **Kyverno GeneratingPolicies `synchronize: false`** (`oidc-cluster-admin-crd-roles`, `oidc-tenant-secret-access`): the v1.19.1 gpol watcher restart loop (stale resourceVersion → 410) kept the background controller at ~1 core and restarting on lost leases. Earlier: 2026-10-22 — **KCP resources**: kamaji-etcd CPU request 150m→500m (mgmt; production 250m via atlas) and `controlplane-kamaji-v13`/`-external-v7` (scheduler memory limit 512Mi, OOMKilled at 256Mi during the etcd roll). Earlier the same day: **KCP stability**: kamaji-etcd `--heartbeat-interval=500 --election-timeout=5000` + hard spread (maxSkew 1, `nodeTaintsPolicy: Honor`) on mgmt and production; new `controlplane-kamaji-v12`/`-external-v6` (all three Kamaji ClusterClasses rotated) with 60s/40s/5s controller-manager + scheduler leader-election leases. Tenant controller-managers/schedulers (and production's own, hosted on mgmt) restarted ~1/h on `leaderelection lost` during kamaji-etcd stalls. Earlier: 2026-10-21 — **OpenChoreo secrets on mgmt**: dedicated ClusterSecretStore `openchoreo-vault` (`clusters/mgmt/crossplane/vault/openchoreo-secrets.yaml`, chihiro-style: Crossplane policy `openchoreo-secrets` + role `openchoreo-vault` on the `clusters/mgmt` mount), used by hestia's mgmt DataPlane. OpenChoreo's portal PushSecrets got 403 through `vault-backend`, whose hand-made `kubernetes` role `external-secrets` is read-only. Earlier the same day: **Tenant control-plane headroom** (`controlplane-kamaji-v11`/`-external-v5`, all three Kamaji ClusterClasses rotated): kube-apiserver CPU request 750m + memory limit 6144Mi, controller-manager 100m/512Mi, scheduler 20m/256Mi. The platform tenant apiserver was OOMKilled at ~4.2Gi every ~20 min on the CPU-saturated production workers. Earlier: 2026-10-04 — **hephaestus images are public**: Glance `publicize_image` allows admin-project members; the `hephaestus-ci` app-cred (and its GitHub secret) is kept. Earlier: **Glance `image_size_cap` 20 GiB** (yaook's 5 GiB default rejected the raw hephaestus-kaas images with 413). Earlier: **`hephaestus-ci` app-cred** (admin project, Glance-only access rules) for the hephaestus workflow that publishes `hephaestus-kaas-*`images for CAPO. Earlier: **CRD roles skip names over 63 chars** (one such CRD, from ESO, failed whole generation batches on production, leaving ~100 CRDs without a role). Earlier: 2026-09-30 — **Stale oidc-rbac copy removed from`capi-management`** (it bound `kube-user`to`cluster-admin`; no cluster uses the profile). Earlier: **OIDC guardrails on `platform`and`production`** (`sveltos.argus.rpcu.io/kyverno: enabled`in`clusters/mgmt/clusters/{platform,production}.yaml`— Flux-managed Clusters must carry the label in git, a hand-set label is reverted). Earlier: **Secret grants follow chihiro access groups** (oidc-rbac pushes`kube-system/oidc-access-groups`; Kyverno rewrites every per-namespace grant when it changes). Earlier: **OIDC guardrails switched by the `sveltos.argus.rpcu.io/kyverno`label** (chihiro sets it on every cluster it creates; set by hand elsewhere — #843's managed-by condition reverted). Earlier: **OIDC Secret protection (phase 1b, test only)**: oidc-cluster-admin loses cluster-wide Secret access (per-namespace grants generated by Kyverno only where no Sveltos Secret lives, revoked when one appears); Sveltos Secrets unusable from pods/exec in shared namespaces; the Flux (cluster-admin, no default SA) and External Secrets (ClusterSecretStore) confused-deputy paths closed for OIDC users. Earlier: **OIDC guardrails reworked (phase 1, staged)**:`oidc-cluster-admin`(no impersonate/escalate/bind, no admission-policy writes, per-CRD roles generated by Kyverno) replaces`cluster-admin`for OIDC groups on clusters opted in with`.../kyverno`; Kyverno `ClusterPolicy`s replaced by CEL `ValidatingPolicy`s (mostly native VAPs, OIDC-only matchConditions on Zitadel usernames `<issuer>#<id>`) covering platform namespaces incl. exec/scale/tokens, Sveltos/Kyverno/Flux-takeover add-ons, Nodes, SA escalation and privileged workloads. Earlier: **`NodeCPUHigh`no longer notifies Discord** (warning only; muted by a route + the`always`mute timing, still visible in Grafana). Earlier: **chihiro moved to hestia/OpenChoreo**: argus
keeps only its support objects (OIDC chain, session key, Vault push,`chihiro-external`SA +`chihiro-viewer-role`); deployment, Service/LB,
HTTPRoute, Dragonfly and form config removed. Earlier the same day: chihiro secrets pushed to Vault
(`secrets-mgmt/chihiro`, `secrets-production/chihiro`) + `chihiro-external`SA
for the OpenChoreo deployments;`openchoreo-control-plane` profile publishes the
agent CA cert to platform. Earlier the same day: **OpenChoreo data-plane agents as code**: mgmt
(`clusters/mgmt/openchoreo-data-plane.yaml`, shared agent CA; trust-manager
now on mgmt for `rpcu-ca-trust`) and opt-in
workload clusters (Sveltos `openchoreo-data-plane`profile;`production`labelled, chihiro`openchoreoDataPlane` toggle). Earlier: 2026-09-29 — **chihiro v0.8.3** ("More details" button opens the cluster page). Earlier the same day: **chihiro v0.8.0 with Sveltos add-on status**
(`clusters/mgmt/apps/chihiro`: image bump, `CHIHIRO*SVELTOS_ENABLED=true`,
read RBAC on `clustersummaries`). Earlier: 2026-09-28 — **Tenant CP probes actually applied**
(`controlplane-kamaji-v10`/`-external-v4`: component-level probes so the CAPI
Kamaji provider stops dropping them; fixes production controller restart storms).
Earlier the same day: **Cheap RabbitMQ probes** via a MutatingAdmissionPolicy
(`clusters/openstack/yaook-rabbitmq-probes.yaml`, ~2.3 cores saved fleet-wide once
brokers restart). Earlier the same day: **Fleet-wide requests/limits pass + hypervisor
partition.** Right-sized every repo-managed workload on openstack, mgmt and the
Sveltos bases from 72h Mimir (fixed 6 charts whose `resources`keys were
silently dropped; kamaji tenant apiservers via new`controlplane-kamaji-v8`/`-external-v2`, then `-v9`/`-external-v3`with relaxed tenant probes; cilium agent OOMs on production; vault
and yaook operators no longer BestEffort). Added the nova placement reservation
CronJob (§8 "Hypervisor partition"); OVN per-node agents deliberately untouched
(VM eviction trap). — Prior: August 2026 — **Added a Kyverno policy-engine Sveltos add-on
with OIDC-user guardrails.** New`infrastructure/kyverno/`component: the Helm
chart base (HelmRepository/HelmRelease/namespace, chart v3.9.0 / app v1.19.0,`kyverno`ns, single-replica controllers, webhook`resourceFilters`excluding
kube-system/flux-system/projectsveltos/kyverno) +`policies/`(own Flux
Kustomization) holding two`ClusterPolicy`guardrails, both`validationFailureAction: Enforce`, **scoped to OIDC users only** by matching the
bare Zitadel groups `kube-admin`/`kube-user`(the only identities carrying them —`usernameClaim: sub`+ empty groupsPrefix; SAs are`system:serviceaccounts:*`,
node/kubeadm `system:\*`, so platform reconcilers via SAs are never matched):
`protect-sveltos-resources`denies CREATE/UPDATE/DELETE on any resource labelled`projectsveltos.io/reason: Resources`(Sveltos stamps this on EVERY addon
resource it deploys; the precondition checks BOTH`request.object`and`request.oldObject`so DELETE is covered, and a missing label resolves to null →
false);`protect-kube-system`denies writes in the`kube-system`namespace and on
the`kube-system`Namespace object. Delivered via`infrastructure/sveltos/clusterprofiles/kyverno.yaml`(Flux takeover, same
pattern as dragonfly,`dependsOn: flux-instance`, label
`sveltos.argus.rpcu.io/kyverno: enabled`, default OFF) pushing TWO Flux
Kustomization CRs — `kyverno`then`kyverno-policies` (`dependsOn: kyverno`) so
the ClusterPolicy CRs never land before their CRDs. Registered in the
clusterprofiles `kustomization.yaml`; chihiro gained a `kyverno` boolean toggle
(`clusters/mgmt/apps/chihiro/config.yaml`, default OFF, path
`metadata.labels.'sveltos.argus.rpcu.io/kyverno'`) + the matching
`sveltos.argus.rpcu.io/kyverno: {{ chihiro.kyverno }}`label in`cluster.template`.
Chart added to the §2 version table (kyverno 3.9.0). All `kustomize build`
targets green (`infrastructure/kyverno`, `infrastructure/kyverno/policies`,
`infrastructure/sveltos/clusterprofiles`, `clusters/mgmt`); prettier clean. —
Prior: **Moved Mimir off the filesystem backend onto
Ceph S3 to stop the unbounded ingester-PVC growth.** The `storage-mimir-ingester-0`PVC had climbed to 47.8 GB / 91% of 50Gi (+~3 GB/day) holding 355 uncompacted`level:1`blocks dating back 34 days, despite a 72h retention. Verified live that`common.storage.backend: filesystem`is the root cause: the mimir-distributed
chart runs ingester/compactor/store-gateway as separate pods each with its own
PVC, so the ingester shipped blocks to a`/data/blocks`only it could see; the
compactor logged`discovered users from bucket users=0`, never compacted, never
wrote a `bucket-index.json.gz`or any`deletion-mark.json`, and never applied
retention (and the store-gateway loaded 0 blocks, so long-term queries returned
nothing). Fix: added an `ObjectBucketClaim` `mimir-bucket`
(`infrastructure/rook/configs/mimir-bucket.yaml`, reusing the `ceph-bucket`StorageClass) creating bucket`mimir`on the openstack Ceph RGW; a`mimir-s3`
`ExternalSecret` (`infrastructure/mimir/externalsecret.yaml`, Vault
`secrets-mgmt/mimir`) rendering the OBC creds; and switched
`infrastructure/mimir/helmrelease.yaml` `common.storage`to`s3`(endpoint`s3.rpcu.vpn`, `insecure: false`+`http.insecure_skip_verify: true`,
`bucket_lookup_type: path`, `dualstack_enabled: false`, creds via
`global.extraEnvFrom`→`${AWS\**}`expanded by`-config.expand-env`). Removed the
filesystem dirs, shrank the ingester PVC 50Gi→10Gi (head+WAL only; needs a
StatefulSet recreate — see §8) and sized compactor 10Gi / store-gateway 5Gi for
S3 scratch/index-headers. Chart bumped to v6.2.0 in the docs. Manual prereq
(`infrastructure/vault/README.md`, "Mimir S3 bucket bootstrap"): seed
`secrets-mgmt/mimir`+ attach a`mimir`Vault policy to the`external-secrets`role BEFORE Flux reconciles, or the pods crash on the missing`${AWS\_\_}`env. All`kustomize build` targets green (`infrastructure/{mimir,rook/configs}`,
`clusters/{mgmt,openstack}`); `helm template`confirms`blocks_storage`inherits
the S3 backend and`mimir-s3`is wired via`envFrom`. — Prior: **Granted the
kubeadm bootstrap SA read on
KamajiControlPlane (CAPI v1.14.0 compat).** As of Cluster API v1.14.0 (PR
kubernetes-sigs/cluster-api#13433) the kubeadm bootstrap controller resolves the
control-plane version by reading `Cluster.spec.controlPlaneRef`; on Kamaji-backed
clusters that `get kamajicontrolplanes`is forbidden for the SA`system:serviceaccount:capi-kubeadm-bootstrap-system:capi-kubeadm-bootstrap-manager`—
upstream bootstrap RBAC only covers`kubeadmcontrolplanes`— so DataSecret
generation fails with`failed to read control plane version: ... is forbidden`.
Added `infrastructure/cluster-api-providers/rbac-kamaji-bootstrap.yaml`(ClusterRole + ClusterRoleBinding`capi-kubeadm-bootstrap-kamaji-read`, get/list/watch
on `kamajicontrolplanes`) and wired it into that dir's `kustomization.yaml`.
`kustomize build infrastructure/cluster-api-providers`green. — Prior:
**Fixed the kamaji-apiserver-proxy
CiliumLocalRedirectPolicy on Cilium ≥1.20.** The LRP used`addressMatcher`on the`kubernetes.default` ClusterIP (`10.107.0.1:443`); on 1.20 Cilium hard-refuses an
`addressMatcher` LRP whose IP is owned by an existing Service
(`level=error msg="LocalRedirectPolicy matches an address owned by an existing
service => refusing to override" serviceName=default/kubernetes`, confirmed live
on `test`). The CR is accepted (`cilium-dbg lrp list`shows the mapping) but the
eBPF LB map is never rewritten —`cilium-dbg service list`keeps`10.107.0.1:443`as plain`ClusterIP`(0 backends), never`LocalRedirect`, so in-cluster apiserver
traffic black-holes; restarting the agent can't fix it (refusal re-emitted every
boot — this is what put the out-of-cluster `dike`controller into an infinite
cilium-agent restart loop on`test`). Switched
`infrastructure/sveltos/clusterprofiles/kamaji-apiserver-proxy.yaml`to`serviceMatcher`(serviceName`kubernetes`, ns `default`) — the supported way to
redirect a Service-owned frontend. serviceMatcher forces two namespace moves
(both verified live): the LRP must be in the target Service's namespace, and the
backend pods must be in the LRP's namespace. So the WHOLE proxy stack (LRP +
Caddy DaemonSet + Caddyfile ConfigMap + the two synced TLS/CA Secrets in
`kamaji-apiserver-proxy-certs.yaml`) moved from the dedicated
`kamaji-apiserver-proxy`namespace into`default`; the `namespace.yaml`for that
ns was dropped. Verified end-to-end on`test`: a serviceMatcher LRP in `default`with a node-local backend flips service`#45`to`LocalRedirect 1 => <node-local>:6443 (active)`in both`cilium-dbg service list`and`bpf lb list`on both nodes. Also dropped the service-CIDR arithmetic (no
longer needed — serviceMatcher resolves the ClusterIP by name).`kustomize build
infrastructure/sveltos/clusterprofiles`green; prettier clean. NOTE:`dike` is
running out-of-cluster at mgmt (`dike-system`), not deployed by argus (§1 records
it as removed); it was scaled to 0 during debugging to stop the restart loop.
— Prior: **Moved cert-manager ServiceMonitor ownership to
the monitoring add-on and broke the monitoring↔cert-manager CRD deadlock.**
A cluster opting into BOTH add-ons (`lab`) wedged cert-manager's HelmRelease on
`no matches for kind "ServiceMonitor"`: the cert-manager Sveltos profile
re-enabled the chart SM when `sveltos.argus.rpcu.io/monitoring: enabled`, but the
SM CRD ships only with kube-prometheus-stack (the `monitoring`add-on), and the`monitoring`ClusterProfile`dependsOn: cert-manager`→ the add-on that provides
the CRD waited on the add-on that needed it (permanent cycle). Fix: (1) added a
**standalone**`infrastructure/monitoring/cert-manager-servicemonitor.yaml`(ns`monitoring`, label `release: kube-prometheus-stack`, `namespaceSelector:
[cert-manager]`, faithful repro of the chart SM against v1.21.1) wired into
`infrastructure/monitoring/kustomization.yaml`— the component that ships the CRD
now ships the SM, so it can never race itself; (2) set the cert-manager base`prometheus.servicemonitor.enabled: false`**unconditionally** and REMOVED the SM
re-enable patches from`clusters/mgmt/cert-manager.yaml`+`clusters/openstack/cert-manager.yaml`and the templated gate from the`cert-manager-install`ConfigMap in`infrastructure/sveltos/clusterprofiles/cert-manager.yaml`(ConfigMap no longer`projectsveltos.io/template`); (3) removed `cert-manager`from the`monitoring`Sveltos profile`dependsOn` (`infrastructure/sveltos/clusterprofiles/monitoring.yaml`)
— the `root-mgmt`CA templateResourceRef reads a static mgmt Secret and
kube-prometheus-stack installs its CRDs via`install/upgrade.crds: CreateReplace`with no cert-manager webhook dependency, so the edge was never needed.`test`(monitoring off) unaffected;`lab`/`production`(both add-ons) converge. All`kustomize build` targets green (`infrastructure/{monitoring,cert-manager}`,
`clusters/{mgmt,openstack}`, `infrastructure/sveltos/clusterprofiles`).
— Prior: **Removed the `dike`Sveltos add-on**
(deleted`infrastructure/sveltos/clusterprofiles/dike.yaml`and its entry in that
dir's`kustomization.yaml`; also dropped the corresponding §1 add-on entry and
the Renovate plain-`image:`note for`zot.rpcu.io/public/dike`). The companion
controller for the kamaji-apiserver-proxy didn't work, so it's gone.
— Prior: **Fixed three
dead top-level keys in `infrastructure/kamaji/values.yaml`** (`etcd:`,
`datastore:`, `gatewayAPI:`).
None of them are kamaji chart keys — verified against the chart embedded in the
live Helm release secret, `clastix/kamaji@master`+`clastix/kamaji-etcd@master`on GitHub, and a`.Values.\*`template grep (0 references each). They rendered
nothing: the etcd PVC StorageClass was never applied (works only because Cinder
is the cluster default) and the DataStore existed purely on chart defaults.
Moved`deploy`+`datastore.{enabled,name}`under`kamaji-etcd:`(their real
home) and dropped`gatewayAPI`; `helm template`output is **byte-identical**
before/after for both the mgmt base and the atlas production overlay, so this is
a no-op refactor. Left`kamaji-etcd.persistentVolumeClaim.storageClassName`unset on purpose (immutable`volumeClaimTemplates`— see §1/§8). Also added`install`/`upgrade` `remediation.retries: 3`+`timeout: 10m`to`infrastructure/kamaji/helmrelease.yaml`: a failed install previously stalled
forever needing a manual `flux reconcile --force`(hit on production 2026-08-09
via the`DataStore/default`finalizer deadlock, both now documented in §8
"Kamaji"). — Prior: **Split the ClusterClasses out of the`cluster-api-templates`Flux Kustomization** into a new`cluster-api-clusterclasses` one (`infrastructure/cluster-api-clusterclasses/`+
the second Kustomization object in`clusters/mgmt/cluster-api-templates.yaml`,
`dependsOn: cluster-api-templates`; the Sveltos `capi-management`bundle mirrors
the split). The old single Kustomization had no intra-set apply ordering, so a`-vN`templateRef rotation let the ClusterClass reconcile against a not-yet-present
template → topology/templateRef error that marked the WHOLE Kustomization NotReady
and dragged the valid templates down, retrying forever. Now`cluster-api-templates`holds ONLY the versioned templates and runs`wait: true`(statusless CRs → Ready
immediately);`cluster-api-clusterclasses` adopts them (`wait`omitted to avoid the
topology-controller wedge);`clusters`now`dependsOn: cluster-api-clusterclasses`.
Prune-safe handoff: `cluster-api-templates`was set`prune: false`for ONE commit
(so dropping the ClusterClasses from its inventory did NOT delete them; the
new Kustomization adopted them in place via server-side apply, owner-label change
only) and is now restored to`prune: true`. Backstop: the CAPI `validation.clusterclass.cluster.x-k8s.io`webhook
hard-refuses deletion of any in-use ClusterClass (verified live —`openstack-default`/`openstack-kamaji`can't be pruned while`mgmt`/`production`reference them). Prior substantive change: Wired the **capi-janitor** into the
Sveltos`capi-management`bundle so a workload cluster promoted to a management
cluster (label`sveltos.argus.rpcu.io/capi-management: enabled`) gets the janitor
too. Added a `capi-janitor.yaml` Flux Kustomization
(`path: ./infrastructure/capi-janitor`, `dependsOn: cluster-api-providers`,
`wait: true`) to the `capi-management-flux-kustomizations`ConfigMap in`infrastructure/sveltos/clusterprofiles/capi-management.yaml`, mirroring
`clusters/mgmt/capi-janitor.yaml`. Without it, deleting an `OpenStackCluster`on
the promoted mgmt cluster would hit the OCCM-LB-holds-network teardown deadlock.
The base is self-contained (namespace/SA/RBAC/CA-bundle/Deployment) so a plain
Flux takeover suffices (same pattern as`capo-identity`/`cluster-api-templates`).
Prior substantive change: Added the **capi-janitor-openstack** operator on
mgmt (`infrastructure/capi-janitor/`plain manifests: namespace`capi-janitor-system`, SA, ClusterRole/Binding, single-replica Recreate
Deployment pulling `zot.rpcu.io/public/capi-janitor-openstack-go:latest`built by`../capo-janitor`; wired via `clusters/mgmt/capi-janitor.yaml`Flux Kustomization`dependsOn: cluster-api-providers`, registered in `clusters/mgmt/kustomization.yaml`).
It watches CAPO `OpenStackCluster`CRs, adds the`janitor.capi.stackhpc.com`finalizer, and on deletion purges OCCM/Cinder-CSI leftovers (FIPs, Octavia LBs,
SGs, Cinder volumes+snapshots, appcred) before CAPO tears down the network. The
cluster name it matches tagged resources against comes from the CAPI-managed`cluster.x-k8s.io/cluster-name`label the topology controller already puts on the
generated OpenStackCluster (verified live on`mgmt`/`production`) — no
ClusterClass/CR change was needed. Prior substantive change: Added a **dragonfly**
Sveltos add-on
(`infrastructure/sveltos/clusterprofiles/dragonfly.yaml`, registered in that
dir's `kustomization.yaml`): a Flux-takeover ClusterProfile gated by
`sveltos.argus.rpcu.io/dragonfly: enabled` that installs the DragonflyDB operator
(Redis-compatible) on opt-in workload clusters via the SAME base mgmt uses
(`./infrastructure/dragonfly`); the Dragonfly INSTANCE stays app-owned (atlas
production's zot registry consumes one as its Redis remoteCache). Added the
matching chihiro toggle (`clusters/mgmt/apps/chihiro/cm.yaml`: `dragonfly`
boolean, default OFF, injects the label) and pre-enabled it on the production
Cluster CR (`clusters/mgmt/clusters/production.yaml`). Prior substantive change:
Made Sveltos add-on ServiceMonitors
**monitoring-gated** so they only deploy where the Prometheus Operator CRDs
exist: split the flux SM out of `infrastructure/fluxcd/operator`into`infrastructure/fluxcd/monitoring`(mgmt/openstack`flux-operator.yaml`add a`flux-metrics`Kustomization`dependsOn: monitoring`; the `monitoring`Sveltos
profile pushes it to opt-in workload clusters), and defaulted the cert-manager
base`prometheus.servicemonitor.enabled: false`, re-enabled via HelmRelease
`values`patches on mgmt/openstack + a templated`cert-manager-install`ConfigMap
gated on the`sveltos.argus.rpcu.io/monitoring`Cluster label (see §8
"monitoring-gated ServiceMonitors"). Prior substantive change: cert-manager
expiry alerts switched to percentage-of-lifetime thresholds (<10% critical, <20%
warning) via`certmanager_certificate_not_before_timestamp_seconds`
(`rules-certmanager.yaml`, `cert-manager-dashboard.yaml`). Prior notable work:
`rules-node.yaml` `for`10m→1h on`NodeCPUHigh`/`NodeMemoryHigh`; cert-manager
metrics enablement; the Grafana-`$cluster`alert bug fix + Crossplane`DeploymentRuntimeConfig` `v1beta1` fix; mgmt workload resource sizing; KSM
customResourceState for Flux CRDs; FluxCD dashboard/monitoring; fleet-wide yaook
DB BestEffort fix; openstack-exporter + dashboard rewrites; ECDSA-P256 control
planes; Grafana Operator/DaaS migration. See git history for full detail.
