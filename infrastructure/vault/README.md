# Vault (mgmt cluster)

HashiCorp Vault deployed in **HA mode with integrated Raft storage** (3-node
quorum, no external Consul) on the mgmt cluster.

- Namespace: `vault`
- Replicas: 3 (StatefulSet). The chart's server podAntiAffinity is
  `requiredDuringSchedulingIgnoredDuringExecution` on hostname, so the 3 pods
  **require 3 distinct schedulable nodes** — fewer nodes leave the extras
  `Pending`. Drop `server.ha.replicas` (e.g. to 1) if mgmt is smaller.
- Storage: one 10Gi Cinder PVC per replica (`cinder-delete` StorageClass),
  backing Raft.
- TLS: disabled in-cluster (`global.tlsDisable: true`); external TLS is
  terminated at the shared kgateway `https` Gateway via the `httproute.yaml`
  at `vault.mgmt.rpcu.lan` (root-mgmt CA wildcard cert `rpcu-lan-wildcard-tls`).
  The HTTPRoute targets the chart's leader-aware `vault` service.
- The chart's bundled Ingress is disabled — this cluster routes ingress through
  the Gateway API (kgateway), not an Ingress controller.
- Readiness probe enabled (Service only routes to unsealed pods); liveness
  probe disabled (a sealed pod must not be killed during bootstrap/unseal).

## Bootstrap an HA Raft cluster for the first time

All pods start **sealed**. Initialise on the first pod, then unseal it, then
join + unseal the rest.

1. Initialise + unseal the first node (`vault-0`):

   ```
   kubectl -n vault exec -it vault-0 -- vault operator init -key-shares=3 -key-threshold=2
   # record the unseal keys + root token, then unseal (run 2 of the 3 keys):
   kubectl -n vault exec -it vault-0 -- vault operator unseal <key1>
   kubectl -n vault exec -it vault-0 -- vault operator unseal <key2>
   ```

2. Join + unseal the remaining nodes (`vault-1`, `vault-2`):

   ```
   kubectl -n vault exec -it vault-1 -- \
     vault operator raft join http://vault-0.vault-internal:8200
   kubectl -n vault exec -it vault-1 -- vault operator unseal <key1>
   kubectl -n vault exec -it vault-1 -- vault operator unseal <key2>
   # repeat for vault-2
   ```

3. Verify the Raft peer set (from an unsealed pod, logged in with the root token):

   ```
   kubectl -n vault exec -it vault-0 -- vault operator raft list-peers
   ```

Every pod starts sealed again after any restart and must be re-unsealed
(manually with the recorded keys, or via an auto-unseal mechanism).

## Backup and restore

`backup.yaml` sends a Raft snapshot to Garage on sunraku every night
(`rpcu-backups/vault-mgmt`, restic, 7 daily + 4 weekly copies). Grafana alerts
when the last good one is over 27h old.

**Keep these outside Vault and outside the clusters** (password manager). Without
the first two the backups cannot be read:

- 2 of the 3 Vault unseal keys (the snapshot is encrypted with them)
- the restic password (`restic-password` in `secrets-production/volsync/garage`)
- the Garage access key + secret and `ca.crt` (same path; replaceable, on sunraku)

A second copy of the whole bucket goes to Google Drive daily (atlas
`infrastructure/backups/offsite/`): folder `rpcu-backups/current/vault-mgmt`.
It needs neither sunraku nor a cluster: download that folder, then
`restic -r <folder> restore latest --target .` with the same restic password.
Full steps for a temporary Vault on a laptop, root token included: aletheia
`backups/everything-down.md`. Since Vault 2 (CVE-2026-5807) `generate-root`
needs a login unless the server config has
`enable_unauthenticated_access = ["generate-root"]`: without the original root
token, a restored Vault needs it to give a new one.

Restore, on any machine that can reach Garage:

```bash
export RESTIC_REPOSITORY=s3:https://garage.rpcu.io:3943/rpcu-backups/vault-mgmt
export RESTIC_CACERT=ca.crt AWS_DEFAULT_REGION=garage
export AWS_ACCESS_KEY_ID=… AWS_SECRET_ACCESS_KEY=… RESTIC_PASSWORD=…
restic restore latest --target .        # -> ./snapshot/vault.snap
```

Then, on a freshly initialised and unsealed Vault (same version or newer), logged
in with its root token:

```bash
vault operator raft snapshot restore -force vault.snap
```

Vault seals itself: unseal it with the **original** keys, not the new ones, and
update the `thresholdkeys` Secret of vault-unseal-controller if it held the new
ones.

**Never unseal a restored copy next to the live Vault with network access**: it
would expire leases and could revoke credentials that are in use. Tested on
2026-12-24 up to the unseal step.

## Crossplane bootstrap (one-time manual)

After Vault is initialised and unsealed, run these once:

```bash
export VAULT_POD="kubectl -n vault exec -it vault-0 --"

# Enable a per-cluster KV v2 mount for the mgmt cluster (secrets-mgmt).
# Per-cluster mount convention: each cluster reads from its own secrets-<cluster>
# mount. The Sveltos vault-auth add-on
# (infrastructure/sveltos/clusterprofiles/vault-auth.yaml) provisions the
# equivalent secrets-<cluster> mounts/policies/auth-backends for workload
# clusters; this is the manual equivalent for mgmt itself.
$VAULT_POD vault secrets enable -path=secrets-mgmt kv-v2

# Enable Kubernetes auth (for ESO)
$VAULT_POD vault auth enable kubernetes
$VAULT_POD vault write auth/kubernetes/config \
  kubernetes_host="https://kubernetes.default.svc"

# Create policy for Crossplane (reads its AppRole creds from secrets-mgmt/crossplane)
$VAULT_POD vault policy write crossplane - <<'EOF'
path "secrets-mgmt/data/crossplane" {
  capabilities = ["read"]
}
path "secrets-mgmt/data/crossplane/*" {
  capabilities = ["read", "list"]
}
path "secrets-mgmt/metadata/crossplane/*" {
  capabilities = ["list"]
}
path "auth/approle/login" {
  capabilities = ["create", "update"]
}
EOF

# Create AppRole for Crossplane
$VAULT_POD vault write auth/approle/role/crossplane \
  token_policies=crossplane \
  token_ttl=1h

# Get credentials and seed them
ROLE_ID=$($VAULT_POD vault read -field=role_id auth/approle/role/crossplane/role-id)
SECRET_ID=$($VAULT_POD vault write -f -field=secret_id auth/approle/role/crossplane/secret-id)

$VAULT_POD vault write auth/kubernetes/role/external-secrets \
  bound_service_account_names=vault-auth \
  bound_service_account_namespaces=external-secrets \
  policies=crossplane \
  ttl=1h

$VAULT_POD vault kv put secrets-mgmt/crossplane \
  role-id="$ROLE_ID" \
  secret-id="$SECRET_ID"
```

Once done, the Crossplane resources in `clusters/mgmt/crossplane/vault/` take over:

- `vault-backend` ClusterSecretStore (ESO reads from Vault via K8s auth)
- `vault-creds` ExternalSecret (renders AppRole credentials for Crossplane)
- `default` ProviderConfig (Crossplane Vault provider authenticates)
- `cert-manager` AppRole (Crossplane creates per-cluster cert auth)

## Grafana alerting bootstrap (one-time manual)

`infrastructure/grafana/alerting/` sends Grafana alert notifications to Discord.
The webhook URL is pulled from this Vault by the `grafana-discord-webhook`
ExternalSecret (ns `monitoring`) through the `vault-backend` ClusterSecretStore.

Note the ESO authorisation gap: the Kubernetes-auth role `external-secrets`
created above is bound **only** to the `crossplane` policy, which grants read on
`secrets-mgmt/data/crossplane*` and nothing else. The store is scoped to the
whole `secrets-mgmt` mount, but reading any other path returns 403. So a second
policy is needed — do not widen `crossplane`, whose name is meant to describe
its scope:

```bash
export VAULT_POD="kubectl -n vault exec -it vault-0 --"

# Policy granting ESO read access to the Grafana secrets only
$VAULT_POD vault policy write grafana - <<'EOF'
path "secrets-mgmt/data/grafana" {
  capabilities = ["read"]
}
EOF

# Attach it ALONGSIDE the existing crossplane policy (this overwrites the role,
# so both must be listed — omitting `crossplane` breaks the Crossplane AppRole
# ExternalSecret).
$VAULT_POD vault write auth/kubernetes/role/external-secrets \
  bound_service_account_names=vault-auth \
  bound_service_account_namespaces=external-secrets \
  policies=crossplane,grafana \
  ttl=1h

# Seed the Discord webhook URL (Discord: Server Settings -> Integrations ->
# Webhooks -> New Webhook -> Copy Webhook URL)
$VAULT_POD vault kv put secrets-mgmt/grafana \
  discord-webhook-url="https://discord.com/api/webhooks/<id>/<token>"
```

Verify ESO picked it up:

```bash
kubectl -n monitoring get externalsecret grafana-discord-webhook
# STATUS should be SecretSynced
```

Until this is done the alert rules still evaluate, but the Discord contact point
has no URL and notifications are not delivered.

## OpenChoreo secrets on mgmt (no manual step)

OpenChoreo (hestia) reads and writes DataPlane secrets through the DataPlane's
`secretStoreRef`. Portal secrets are pushed with a PushSecret in
`openchoreo-kv-<namespace>` to `secret/<namespace>/generic/<name>`. On mgmt
the shared `vault-backend` store authenticates as the hand-made
`external-secrets` role above, which is read-only on a few paths, so those
pushes failed with 403. Instead, the mgmt DataPlane uses its own store,
`openchoreo-vault`, built the same way as chihiro's pushes and fully managed by
Crossplane (`clusters/mgmt/crossplane/vault/openchoreo-secrets.yaml`): policy
`openchoreo-secrets` (read/write `secrets-mgmt/{data,metadata}/secret/*` and
read `secrets-mgmt/data/chihiro`) and role `openchoreo-vault` on the
`clusters/mgmt` mount, bound to `external-secrets/openchoreo-vault`. A new git
SecretReference targeting mgmt needs its key added to that policy.

Check on mgmt:

```bash
kubectl get clustersecretstore openchoreo-vault      # READY True
kubectl -n openchoreo-kv-rpcu get pushsecret         # STATUS Synced
```

## Mimir S3 bucket bootstrap (one-time manual)

Grafana Mimir (ns `monitoring`, mgmt) stores its TSDB blocks in a Ceph S3 bucket
on the **openstack** cluster instead of a local filesystem PVC (a filesystem
backend is not a shared object store, so the compactor never compacts/retains and
the ingester PVC grows unbounded — see `infrastructure/mimir/helmrelease.yaml`).
The bucket + a scoped RGW user are created by the ObjectBucketClaim in
`infrastructure/rook/configs/mimir-bucket.yaml` (openstack); its credentials must
be copied into the mgmt Vault so the `mimir-s3` ExternalSecret
(`infrastructure/mimir/externalsecret.yaml`) can inject them.

```bash
# 1. Read the OBC-generated credentials from the OPENSTACK cluster
export KUBECONFIG=~/.kube/configs/rpcu/openstack.kubeconfig
AK=$(kubectl -n rook-ceph get secret mimir-bucket -o jsonpath='{.data.AWS_ACCESS_KEY_ID}' | base64 -d)
SK=$(kubectl -n rook-ceph get secret mimir-bucket -o jsonpath='{.data.AWS_SECRET_ACCESS_KEY}' | base64 -d)

# 2. Seed them into the mgmt Vault (secrets-mgmt/mimir)
export KUBECONFIG=~/.kube/configs/rpcu/kubernetes-admin@mgmt.kubeconfig
export VAULT_POD="kubectl -n vault exec -it vault-0 --"
$VAULT_POD vault kv put secrets-mgmt/mimir access-key="$AK" secret-key="$SK"

# 3. Policy granting ESO read access to the Mimir secret only
$VAULT_POD vault policy write mimir - <<'EOF'
path "secrets-mgmt/data/mimir" {
  capabilities = ["read"]
}
EOF

# 4. Attach it ALONGSIDE the existing policies (this overwrites the role, so ALL
#    must be listed — omitting any breaks that consumer's ExternalSecret).
$VAULT_POD vault write auth/kubernetes/role/external-secrets \
  bound_service_account_names=vault-auth \
  bound_service_account_namespaces=external-secrets \
  policies=crossplane,grafana,mimir \
  ttl=1h
```

Verify ESO picked it up:

```bash
kubectl -n monitoring get externalsecret mimir-s3   # STATUS should be SecretSynced
```

Until this is done the `mimir-s3` Secret is absent, so Mimir pods fail to start
(missing `${AWS_ACCESS_KEY_ID}` env). The bucket itself is idempotent — the OBC
recreates the user if deleted, but re-seed Vault with the new keys if it does.

## Vault PKI intermediate bootstrap (one-time manual)

`clusters/mgmt/crossplane/vault/pki-int.yaml` chains a Vault PKI **intermediate
CA** (`pki-int` mount) under the cert-manager **`root-mgmt`** self-signed root.
This intermediate is the shared signer for the per-cluster cert-manager add-on
(`infrastructure/sveltos/clusterprofiles/cert-manager.yaml`): each opt-in
workload cluster gets a Vault PKI _Role_ on this mount whose `allowedDomains` is
locked to `<cluster>.rpcu.lan`, so Vault enforces subdomain isolation between
clusters even though they share one intermediate.

Crossplane creates the `pki-int` mount and asks Vault to generate the
intermediate key + CSR internally (`SecretBackendIntermediateCertRequest`, key
`pki-int`; the private key never leaves Vault). The CSR is written to
`crossplane-system/pki-int-csr` (key `csr`). Signing that CSR with `root-mgmt`
is the one step cert-manager cannot do declaratively (it signs
`CertificateRequest`s that reference an Issuer, not an arbitrary CSR), so do it
once by hand:

1. Extract the Vault-generated CSR:

   ```bash
   kubectl -n crossplane-system get secret pki-int-csr \
     -o jsonpath='{.data.csr}' | base64 -d > /tmp/pki-int.csr
   ```

2. Sign it with the `root-mgmt` CA (private key + cert live in the
   `cert-manager/root-mgmt` secret). Extract them and sign the CSR with openssl
   (CA:TRUE intermediate, pathlen 0, 5-year validity):

   ```bash
   kubectl -n cert-manager get secret root-mgmt \
     -o jsonpath='{.data.tls\.crt}' | base64 -d > /tmp/root-mgmt.crt
   kubectl -n cert-manager get secret root-mgmt \
     -o jsonpath='{.data.tls\.key}' | base64 -d > /tmp/root-mgmt.key

   cat > /tmp/int-ext.cnf <<'EOF'
   basicConstraints = critical, CA:TRUE, pathlen:0
   keyUsage = critical, digitalSignature, cRLSign, keyCertSign
   EOF

   openssl x509 -req -in /tmp/pki-int.csr \
     -CA /tmp/root-mgmt.crt -CAkey /tmp/root-mgmt.key -CAcreateserial \
     -days 1825 -sha256 -extfile /tmp/int-ext.cnf \
     -out /tmp/pki-int.crt
   ```

3. Build the PEM bundle (intermediate first, then the root) and set it back into
   Vault. Either paste it into the `SecretBackendConfigCa` `pemBundle` in
   `pki-int.yaml` and flip `crossplane.io/paused` to `"false"`, or apply it
   directly:

   ```bash
   cat /tmp/pki-int.crt /tmp/root-mgmt.crt > /tmp/pki-int-bundle.pem
   kubectl -n vault exec -i vault-0 -- \
     vault write pki-int/intermediate/set-signed \
     certificate=- < /tmp/pki-int-bundle.pem
   ```

After the signed intermediate is set, the `pki-int` mount can issue certs and
the Sveltos `cert-manager` ClusterProfile's per-cluster PKI Roles become
functional. Clean up `/tmp/root-mgmt.*` afterwards — it is the root CA private
key.
