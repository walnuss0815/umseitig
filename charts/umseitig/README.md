# umseitig

<!-- x-release-please-start-version -->
![Version: 0.1.0](https://img.shields.io/badge/Version-0.1.0-informational?style=flat-square) ![Type: application](https://img.shields.io/badge/Type-application-informational?style=flat-square) ![AppVersion: edge](https://img.shields.io/badge/AppVersion-edge-informational?style=flat-square)
<!-- x-release-please-end -->

Self-hosted app for scanned paper photos, with a separate worker and an optional bundled model server

**Homepage:** <https://github.com/walnuss0815/umseitig>

## Source Code

* <https://github.com/walnuss0815/umseitig>
* <https://github.com/walnuss0815/umseitig/tree/main/charts/umseitig>

## Requirements

Kubernetes: `>=1.28.0-0`

Umseitig is a self-hosted app for scanned paper photos. The chart runs the server and the worker as separate Deployments and needs an external PostgreSQL.

## Prerequisites

### Required with the default values

| Operator | Needed for | Avoid it with |
|----------|------------|---------------|
| none | | |

### Optional

| Operator or CRDs | Needed for |
|------------------|------------|
| [Prometheus Operator](https://prometheus-operator.dev/) CRDs | `serviceMonitor.enabled` |
| [Gateway API CRDs](https://gateway-api.sigs.k8s.io/) | `server.httpRoute.enabled` |
| A CNI that enforces NetworkPolicy | `server.networkPolicy.enabled`, `worker.networkPolicy.enabled`, `models.networkPolicy.enabled` |
| [metrics-server](https://github.com/kubernetes-sigs/metrics-server) | `server.autoscaling.enabled` |
| A GPU device plugin, e.g. the NVIDIA device plugin | a GPU image tag of `models.image.tag` |

The chart needs:

- an external PostgreSQL (`postgres.host`; CI tests 18), see [Install](#install)
- a storage class with `ReadWriteMany` for the default `persistence.data`. Set `persistence.data.accessModes` to `ReadWriteOnce` otherwise, see [Storage](#storage)

## Value shapes

### Secret settings

A secret setting has the keys `value` and `secretKeyRef` (`name` and `key`). The first one that is set wins:

1. `secretKeyRef.name`: the chart reads the key `secretKeyRef.key` of your Secret. `key` is required, `name` and `key` are rendered with `tpl`.
2. `value`: plain text, stored in a Secret the chart manages and referenced through `secretKeyRef`. It is never written into the pod spec.

A required setting that has neither fails rendering and names the key and the options. Prefer `secretKeyRef`: a `value` is stored in the Helm release.

### Probes

`livenessProbe`, `readinessProbe` and `startupProbe` take a Kubernetes probe object and are documented once as a whole. `null` disables a probe; an empty object (`{}`) does not, because Helm merges it into the default. Helm merges maps, so a probe type in your values is added to the default one: set the default type to `null` to replace it.

### Resources

`resources` takes the Kubernetes `resources` object. The defaults set requests and a memory limit, plus a CPU limit of whole cores (at least `1`). Set a key to `null` to remove it.

### Security contexts

`podSecurityContext` and `securityContext` take the Kubernetes security context objects. The defaults run as a non-root user with all capabilities dropped and the `RuntimeDefault` seccomp profile. Helm merges maps: set a key to `null` to remove it, or the whole value to `null`.

## Install

The chart needs an external PostgreSQL. SQLite does not work with a separate worker. [CloudNativePG](https://cloudnative-pg.io/) is the usual choice.

- `secretKey` encrypts the stored Immich keys. Create it with `openssl rand -base64 48`, keep it, and prefer a `secretKeyRef` over a `value`. A new key makes the stored Immich keys unreadable.
- `postgres.host`, `postgres.username` and `postgres.password` are required. With CloudNativePG set `host: <cluster>-rw` and point `username` and `password` through `secretKeyRef` at the Secret `<cluster>-app` (keys `username` and `password`).
- **The password must be URL-safe.** The chart builds `UMSEITIG_DATABASE_URL` as `postgresql+psycopg://$(DB_USERNAME):$(DB_PASSWORD)@<host>:<port>/<database>?sslmode=<mode>`, so a password with `@`, `:`, `/`, `?`, `#`, `%`, `[`, `]` or a space breaks the connection. A `value` with one of these fails rendering; a `secretKeyRef` password cannot be checked.
- `postgres.sslMode` is the libpq `sslmode` (empty is `require`, which encrypts but does not verify the server). `verify-ca` and `verify-full` check the server certificate against `postgres.caSecretKeyRef` (for CloudNativePG the Secret `<cluster>-ca`, key `ca.crt`) and fail rendering without it: the libpq inside the `psycopg[binary]` driver of the image does not read the system CAs (checked with a private CA appended to `/etc/ssl/certs/ca-certificates.crt`, which it did not trust). For a public CA put its bundle into the Secret. `caSecretKeyRef` is ignored for the other modes.

```sh
helm install umseitig charts/umseitig \
  --set baseUrl=https://umseitig.example.com \
  --set secretKey.secretKeyRef.name=umseitig-secrets --set secretKey.secretKeyRef.key=secret-key \
  --set postgres.host=umseitig-db-rw \
  --set postgres.username.secretKeyRef.name=umseitig-db-app --set postgres.username.secretKeyRef.key=username \
  --set postgres.password.secretKeyRef.name=umseitig-db-app --set postgres.password.secretKeyRef.key=password
```

Open the Service (or the Ingress or HTTPRoute) and create the first admin on the setup screen, or run `umseitig create-admin` in the server pod. The default image is `ghcr.io/walnuss0815/umseitig` with the chart's `appVersion` as its tag, so a chart always starts the release it belongs to. `image.pullPolicy` defaults to `IfNotPresent`, and to `Always` for the moving `edge` tag. `image.digest` pins the image and renders `repository@digest`; the tag is then ignored.

Settings without a key of their own go into `server.env` and `worker.env`, e.g. `UMSEITIG_POLL_SECONDS` or `UMSEITIG_MAX_FILE_MB`. Both workloads need the same settings, so set them in both.

## Upgrades

- The server migrates the database when it starts, under a PostgreSQL advisory lock, so concurrent migrations are serialised. The startup probe allows 10 minutes for a migration. The chart has no migration Job and no Helm hook.
- The worker waits until the database is at the head revision, and it is a single `Recreate` pod, so two workers never run against a half-migrated schema.
- With the default `RollingUpdate`, the old server pods turn unready once the new pod has migrated the database, because they no longer match the head revision. Their requests go to the new pods.
- `helm upgrade --wait` waits for the migration. Pass a `--timeout` longer than the slowest migration; the default of 5 minutes is enough for small libraries.
- For a migration that takes longer than 10 minutes, raise `server.startupProbe.failureThreshold` (it counts every 5 seconds): the kubelet restarts the pod when the probe runs out, and the migration starts again.
- **Rolling back after a migration is not supported.** `helm rollback` restores the old pods, but not the old database schema. Back up the database before an upgrade, and restore it to go back (see [Backup and restore](#backup-and-restore)).

## Scaling

`server.replicaCount` above 1 and `server.autoscaling` need a `ReadWriteMany` `persistence.data` or a `persistence.data.existingClaim`; rendering fails otherwise. `server.podDisruptionBudget` is for 2 or more replicas. The worker is always one pod and has no replica key. With a `ReadWriteOnce` data volume the worker has a pod affinity to a server pod, so both run on the same node (set `worker.affinity` to replace it), and an empty `server.strategy` is `Recreate`, because a rolling update could start the new server pod on another node, which cannot attach the volume. With RWX the strategy is `RollingUpdate`. A `server.strategy` of your own always wins. With a `persistence.data.existingClaim`, set `persistence.data.accessModes` to the modes of that claim, because the chart cannot see them.

## Storage

- `/data` (originals, previews, temporary uploads) is the PVC `<fullname>-data`, shared by the server and the worker. It defaults to `ReadWriteMany` and 20Gi. `persistence.data.annotations` carries `helm.sh/resource-policy: keep` by default, so `helm uninstall` leaves the photos in place. Remove the annotation only if you want the volume deleted with the release: set `persistence.data.annotations."helm.sh/resource-policy"` to `null`. Use `persistence.data.existingClaim` for a volume that exists already.
- `/import` (watched folders) and `/export` (folder export targets) are `persistence.import` and `persistence.export`. They are disabled by default: the folder is then an `emptyDir` with a size limit, private to each pod and lost with it. Enable a PVC or set an `existingClaim` (with `ReadWriteMany`, so that the server and the worker share it) to keep files. Set `UMSEITIG_IMPORT_POLLING: "true"` in `worker.env` for volumes where inotify sees nothing (NFS, SMB).
- The pods run as UID and GID 1000 with `fsGroup` 1000 and a read-only root file system. `/tmp` is an `emptyDir` (`server.tmpSizeLimit`, `worker.tmpSizeLimit`); uploads are spooled to `/data/tmp`. The image runs as that user, so the security contexts need no exception.
- `persistence.models` is the model cache of the model server (`ReadWriteOnce`, 20Gi).

## Model server

On by default: the chart starts a llama.cpp server (`models.enabled=false` runs without it) and sets `UMSEITIG_MODEL_URL` (`http://<fullname>-models:8080/v1`) and `UMSEITIG_MODEL_NAME` (`models.model.alias`) on the server and the worker. The app uses it as its default AI reader (`reader_1`), so an upgrade turns reading on at once and queues the whole library for reading once.

The model (about 5.6 GB) downloads on the first start into `persistence.models`; the model pod stays unready until then, the app works meanwhile. Both files are pinned to a commit of the model repository through `models.model.url` and `models.model.mmprojUrl`. llama.cpp cannot check a hash itself; the files in the cache volume should have these sha256 values: `gemma-4-E4B-it-Q4_K_M.gguf` `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87`, `mmproj-F16.gguf` `ddf46c21d7078e95338cfc22306b19b276a29a5ad089023449dd54d4b6170a51`. Plan for up to 12 GiB of memory (`models.resources`); on a CPU, expect reading to be slow. llama.cpp sizes its threads from the CPUs of the node, so the chart sets `LLAMA_ARG_THREADS` from `models.resources.limits.cpu`.

The image tag selects the build, and a GPU needs the device in `models.resources.limits` as well:

| Hardware | `models.image.tag` | `models.resources.limits` | `models.runtimeClassName` | `models.extraArgs` |
|----------|--------------------|---------------------------|---------------------------|--------------------|
| CPU | `server-v1.2.0` | none | none | none |
| Intel, AMD (Vulkan) | `server-vulkan-v1.2.0` | the resource of the device plugin, e.g. `gpu.intel.com/i915: 1` | none | `[--n-gpu-layers, "99"]` |
| NVIDIA (CUDA) | `server-cuda-v1.2.0` | `nvidia.com/gpu: 1` | `nvidia` if the cluster needs it | `[--n-gpu-layers, "99"]` |

`models.nodeSelector` and `models.tolerations` place the pod on a GPU node.

`models.apiKey` makes the model server require a key (`LLAMA_API_KEY`) and gives the same key to the server and the worker (`UMSEITIG_MODEL_API_KEY`). Without it the server has no authentication: any pod that can reach its Service can use it. `/health` stays public, so the probes keep working. `models.networkPolicy.enabled` limits the pods that can reach it, see [Network policies](#network-policies).

## Authentication and metrics

Set `baseUrl`, `oidc.issuer`, `oidc.clientId` and `oidc.clientSecret` to enable single sign-on; the redirect URI is `<baseUrl>/api/v1/auth/oidc/callback`. `oidc.adminGroups`, `oidc.editorGroups` and `oidc.viewerGroups` are comma-separated group names. `/metrics` is served only with a bearer token: set `metricsToken` (for example `openssl rand -base64 32`). The chart does not generate one: while none is set, `/metrics` answers 404. `serviceMonitor.enabled=true` adds a Prometheus Operator ServiceMonitor that reads the token from its Secret; rendering fails without a token.

**Behind an ingress, set `trustedProxies` to the proxy's address range** (e.g. the ingress controller's pod CIDR). Without it the app sees the proxy's IP for every request, so all users share one rate limit and the logs show only the proxy. Behind ingress-nginx, set `nginx.ingress.kubernetes.io/proxy-body-size: 15000m` in `server.ingress.annotations`, because uploads are larger than the controller's default of 1m. One upload request may carry up to 50 times `UMSEITIG_MAX_FILE_MB` (15000 MB by default); with a different `UMSEITIG_MAX_FILE_MB`, set the body size to 50 times that value.

## Network policies

All three NetworkPolicies are off by default and need a CNI that enforces them.

**On a shared cluster, enable `models.networkPolicy` or set `models.apiKey`.** With both off (the default), any pod in any namespace can reach the model server, which decodes the images sent to it. In Docker Compose only the app can reach it.

- `server.networkPolicy`: always allows the port `http`, from `ingressFrom` (everything if empty). The Helm test pod needs a peer in `ingressFrom` too.
- `worker.networkPolicy`: allows no ingress, the worker has no Service.
- `models.networkPolicy`: always allows the port `http` from the server and worker pods, plus `ingressFrom`.

With `egress.enabled`, a policy allows DNS and, for the server and the worker, the PostgreSQL port (`postgres.port`, to any destination) and the model server on port 8080. Everything else needs `extraEgress`: the SSO provider, Immich and external AI readers for the server and the worker, and Hugging Face for the model server (the first start downloads the model). An `ingressFrom` list on the server also applies to Prometheus scraping `/metrics`: add its namespace.

## Backup and restore

What belongs to a backup (the PostgreSQL dump, the data volume and the `secretKey`), why server and worker are scaled to 0 meanwhile, and how to restore onto an empty installation are in the [operations guide](../../docs/operations.md#backup) ([restore](../../docs/operations.md#restore), [update](../../docs/operations.md#update)). Keep the `secretKey` with the backup: with another key the stored export target keys cannot be decrypted.

## Recovery

Run the admin commands in the server pod (`deploy/<fullname>-server`; `<fullname>` is `<release>-umseitig`, or the release name if it already contains `umseitig`):

```sh
# turn local login back on, e.g. after SSO was set up wrongly and locks everybody out
kubectl exec -it deploy/<fullname>-server -- umseitig admin enable-local-login
kubectl exec -it deploy/<fullname>-server -- umseitig admin reset-password <username>
# an admin account without the setup screen; --force when users already exist
kubectl exec -it deploy/<fullname>-server -- umseitig admin create-admin --username <name> --display-name <name> --force
```

The commands read `UMSEITIG_ADMIN_PASSWORD` or ask for the password twice.

## Values

### General

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| image.repository | string | `"ghcr.io/walnuss0815/umseitig"` | Container image repository of the server and the worker |
| image.tag | string | `""` | Image tag. Defaults to the chart's `appVersion` if not set |
| image.digest | string | `""` | Image digest (`sha256:…`) that pins the image: the image is `repository@digest` and the tag is ignored |
| image.pullPolicy | string | `""` | Image pull policy. Empty uses `Always` for the moving `edge` tag and `IfNotPresent` otherwise |
| imagePullSecrets | list | `[]` | Secrets for pulling images from a private registry |
| nameOverride | string | `""` | Override the chart name |
| fullnameOverride | string | `""` | Override the full resource name |
| serviceAccount.create | bool | `true` | Specifies whether a service account should be created |
| serviceAccount.automount | bool | `false` | Automatically mount the service account's API credentials. Umseitig does not need the Kubernetes API |
| serviceAccount.annotations | object | `{}` | Annotations to add to the service account |
| serviceAccount.name | string | `""` | Name of the service account to use. If not set and `create` is `true`, a name is generated using the fullname template |

### Storage

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| persistence.data.enabled | bool | `true` | Create a PersistentVolumeClaim for the data volume, mounted at `/data` by the server and the worker. It holds the originals, previews and temporary uploads. It is shared by both workloads, so `enabled: false` requires `existingClaim` |
| persistence.data.existingClaim | string | `""` | Name of an existing PersistentVolumeClaim to use instead of creating one. Rendered with `tpl` |
| persistence.data.annotations | object | `{"helm.sh/resource-policy":"keep"}` | Annotations to add to the PersistentVolumeClaim. The default keeps the volume when the release is uninstalled |
| persistence.data.labels | object | `{}` | Labels to add to the PersistentVolumeClaim |
| persistence.data.storageClass | string | `""` | Storage class of the PersistentVolumeClaim. Empty omits the field, `-` sets `storageClassName: ""` |
| persistence.data.accessModes | list | `["ReadWriteMany"]` | Access modes of the PersistentVolumeClaim. `ReadWriteMany` lets the server and the worker run on different nodes. Without it the worker is placed on the node of a server pod and the server is `Recreate`. With an `existingClaim`, set the modes of that claim |
| persistence.data.size | string | `"20Gi"` | Size of the PersistentVolumeClaim |
| persistence.import.enabled | bool | `false` | Create a PersistentVolumeClaim for the watched import folders, mounted at `/import`. If `false` and `existingClaim` is not set, an `emptyDir` is used that is lost with the pod |
| persistence.import.existingClaim | string | `""` | Name of an existing PersistentVolumeClaim to use instead of creating one. Rendered with `tpl` |
| persistence.import.annotations | object | `{}` | Annotations to add to the PersistentVolumeClaim, e.g. `helm.sh/resource-policy: keep` to keep it when the release is uninstalled |
| persistence.import.labels | object | `{}` | Labels to add to the PersistentVolumeClaim |
| persistence.import.storageClass | string | `""` | Storage class of the PersistentVolumeClaim. Empty omits the field, `-` sets `storageClassName: ""` |
| persistence.import.accessModes | list | `["ReadWriteMany"]` | Access modes of the PersistentVolumeClaim |
| persistence.import.size | string | `"10Gi"` | Size of the PersistentVolumeClaim |
| persistence.import.sizeLimit | string | `"1Gi"` | Size limit of the `emptyDir` used if `enabled` is `false` and `existingClaim` is not set |
| persistence.export.enabled | bool | `false` | Create a PersistentVolumeClaim for the folder export target, mounted at `/export`. If `false` and `existingClaim` is not set, an `emptyDir` is used that is lost with the pod |
| persistence.export.existingClaim | string | `""` | Name of an existing PersistentVolumeClaim to use instead of creating one. Rendered with `tpl` |
| persistence.export.annotations | object | `{}` | Annotations to add to the PersistentVolumeClaim, e.g. `helm.sh/resource-policy: keep` to keep it when the release is uninstalled |
| persistence.export.labels | object | `{}` | Labels to add to the PersistentVolumeClaim |
| persistence.export.storageClass | string | `""` | Storage class of the PersistentVolumeClaim. Empty omits the field, `-` sets `storageClassName: ""` |
| persistence.export.accessModes | list | `["ReadWriteMany"]` | Access modes of the PersistentVolumeClaim |
| persistence.export.size | string | `"10Gi"` | Size of the PersistentVolumeClaim |
| persistence.export.sizeLimit | string | `"1Gi"` | Size limit of the `emptyDir` used if `enabled` is `false` and `existingClaim` is not set |
| persistence.models.enabled | bool | `true` | Create a PersistentVolumeClaim for the model cache of the model server, mounted at `/models`. The model files (about 5.6 GB) download into it on the first start. If `false` and `existingClaim` is not set, an `emptyDir` is used and the model downloads again after every restart |
| persistence.models.existingClaim | string | `""` | Name of an existing PersistentVolumeClaim to use instead of creating one. Rendered with `tpl` |
| persistence.models.annotations | object | `{}` | Annotations to add to the PersistentVolumeClaim, e.g. `helm.sh/resource-policy: keep` to keep it when the release is uninstalled |
| persistence.models.labels | object | `{}` | Labels to add to the PersistentVolumeClaim |
| persistence.models.storageClass | string | `""` | Storage class of the PersistentVolumeClaim. Empty omits the field, `-` sets `storageClassName: ""` |
| persistence.models.accessModes | list | `["ReadWriteOnce"]` | Access modes of the PersistentVolumeClaim. Only the model pod uses it |
| persistence.models.size | string | `"20Gi"` | Size of the PersistentVolumeClaim |
| persistence.models.sizeLimit | string | `"10Gi"` | Size limit of the `emptyDir` used if `enabled` is `false` and `existingClaim` is not set |

### Database

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| postgres.host | string | not set | Host of the external PostgreSQL. Required, e.g. `umseitig-db-rw` for the read-write Service of a CloudNativePG cluster |
| postgres.port | int | `5432` | Port of the database |
| postgres.username | object | `umseitig` | Database user, exposed to the pods as `DB_USERNAME` and used in `UMSEITIG_DATABASE_URL`. See [Value shapes](#value-shapes) |
| postgres.database | string | `"umseitig"` | Name of the database |
| postgres.password | object | not set | Database password, exposed to the pods as `DB_PASSWORD` and used in `UMSEITIG_DATABASE_URL`. Required. It must be URL-safe: avoid `@`, `:`, `/`, `?`, `#`, `%`, `[`, `]` and spaces. See [Value shapes](#value-shapes) |
| postgres.sslMode | string | `""` | TLS mode of the database connection (libpq `sslmode`), one of `disable`, `allow`, `prefer`, `require`, `verify-ca` and `verify-full`. Empty uses `require`. Set `disable` for a database without TLS. `verify-ca` and `verify-full` need `caSecretKeyRef` |
| postgres.caSecretKeyRef | object | `{"key":"","name":""}` | Secret with the CA certificate (PEM) of the database server, as `name` and `key` (default `ca.crt`). Required for `verify-ca` and `verify-full`, because the database driver does not read the system CAs: for a public CA put its bundle into the Secret. Ignored for the other `sslMode` values |

### Monitoring

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| serviceMonitor.enabled | bool | `false` | Specifies whether a Prometheus Operator ServiceMonitor should be created for the server. It scrapes `/metrics` with `metricsToken`, so that is required |
| serviceMonitor.annotations | object | `{}` | Annotations to add to the ServiceMonitor |
| serviceMonitor.labels | object | `{}` | Extra labels to add to the ServiceMonitor, e.g. the release label your Prometheus selects on |
| serviceMonitor.interval | string | `"30s"` | Scrape interval |
| serviceMonitor.scrapeTimeout | string | `"10s"` | Scrape timeout |
| serviceMonitor.relabelings | list | `[]` | Relabeling rules applied to the targets before scraping, in the Prometheus Operator `relabelings` format |
| serviceMonitor.metricRelabelings | list | `[]` | Relabeling rules applied to the samples before ingestion, in the Prometheus Operator `metricRelabelings` format |

### Extras

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| extraManifests | list | `[]` | Extra Kubernetes manifests to deploy alongside the chart. Each entry is a string or a map and is rendered with `tpl` |

### Application

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| secretKey | object | not set | Key that encrypts the stored secrets such as Immich keys (`UMSEITIG_SECRET_KEY`). Required, at least 32 characters, e.g. the output of `openssl rand -base64 48`. Changing it makes the stored keys unreadable. See [Value shapes](#value-shapes) |
| baseUrl | string | `""` | Public address as opened in the browser (`UMSEITIG_BASE_URL`). Required for SSO and for secure cookies, use `https` behind an ingress |
| trustedProxies | string | `""` | Comma-separated IPs or CIDRs of the reverse proxies whose `X-Forwarded-*` headers are trusted (`UMSEITIG_TRUSTED_PROXIES`). Set it behind an ingress, otherwise every user shares the proxy's IP for rate limits and logs |
| timezone | string | `"UTC"` | Time zone of the pods (`TZ`), see the [tz database](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones) |
| metricsToken | object | not set | Bearer token for `/metrics` (`UMSEITIG_METRICS_TOKEN`), e.g. the output of `openssl rand -base64 32`. `/metrics` answers 404 while it is not set. See [Value shapes](#value-shapes) |

### SSO

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| oidc.issuer | string | `""` | Issuer URL of the OpenID Connect provider (`UMSEITIG_OIDC_ISSUER`). Empty does not set the variable |
| oidc.clientId | object | not set | Client ID (`UMSEITIG_OIDC_CLIENT_ID`). See [Value shapes](#value-shapes) |
| oidc.clientSecret | object | not set | Client secret (`UMSEITIG_OIDC_CLIENT_SECRET`). See [Value shapes](#value-shapes) |
| oidc.scopes | string | `""` | Scopes the app asks for (`UMSEITIG_OIDC_SCOPES`). Empty uses the app's default |
| oidc.groupsClaim | string | `""` | Claim with the user's groups (`UMSEITIG_OIDC_GROUPS_CLAIM`). Empty uses the app's default |
| oidc.adminGroups | string | `""` | Comma-separated groups whose members become admins (`UMSEITIG_OIDC_ADMIN_GROUPS`) |
| oidc.editorGroups | string | `""` | Comma-separated groups whose members become editors (`UMSEITIG_OIDC_EDITOR_GROUPS`) |
| oidc.viewerGroups | string | `""` | Comma-separated groups whose members become viewers (`UMSEITIG_OIDC_VIEWER_GROUPS`) |
| oidc.buttonLabel | string | `""` | Text of the sign-in button (`UMSEITIG_OIDC_BUTTON_LABEL`) |

### Server

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| server.replicaCount | int | `1` | Number of server pod replicas. More than 1 needs `ReadWriteMany` `persistence.data` or an `existingClaim` |
| server.strategy | object | `{}` | Deployment update strategy. Empty uses `Recreate` if `persistence.data.accessModes` has no `ReadWriteMany` (a new pod on another node could not attach the volume) and `RollingUpdate` otherwise. With an `existingClaim`, set `persistence.data.accessModes` to the modes of that claim |
| server.podAnnotations | object | `{}` | Annotations to add to the server pods |
| server.podLabels | object | `{}` | Labels to add to the server pods |
| server.podSecurityContext | object | `{"fsGroup":1000,"fsGroupChangePolicy":"OnRootMismatch"}` | Pod-level security context. Runs as UID and GID `1000` like the image; `fsGroup` makes the data volume writable for that user. See [Value shapes](#value-shapes) |
| server.securityContext | object | `{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsGroup":1000,"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}}` | Container-level security context. The root filesystem is read-only: the server writes to the mounted volumes and `/tmp` only. See [Value shapes](#value-shapes) |
| server.service.type | string | `"ClusterIP"` | Kubernetes Service type |
| server.service.port | int | `8080` | Service port. The server listens on `8080` |
| server.service.annotations | object | `{}` | Annotations to add to the Service |
| server.ingress.enabled | bool | `false` | Specifies whether an Ingress should be created. Behind ingress-nginx set `nginx.ingress.kubernetes.io/proxy-body-size: 15000m` in `annotations` (50 times `UMSEITIG_MAX_FILE_MB`, the most one upload request may carry), because uploads are larger than the controller's default |
| server.ingress.className | string | `""` | Ingress class name |
| server.ingress.annotations | object | `{}` | Annotations to add to the Ingress |
| server.ingress.hosts | list | `[{"host":"chart-example.local","paths":[{"path":"/","pathType":"ImplementationSpecific"}]}]` | Ingress hosts and their paths |
| server.ingress.tls | list | `[]` | Ingress TLS configuration |
| server.httpRoute.enabled | bool | `false` | Specifies whether a Gateway API HTTPRoute should be created |
| server.httpRoute.annotations | object | `{}` | Annotations to add to the HTTPRoute |
| server.httpRoute.parentRefs | list | `[{"name":"gateway","sectionName":"http"}]` | Gateways the HTTPRoute attaches to |
| server.httpRoute.hostnames | list | `["chart-example.local"]` | Hostnames the HTTPRoute matches. Each entry is rendered with `tpl` |
| server.httpRoute.rules | list | `[{"matches":[{"path":{"type":"PathPrefix","value":"/"}}]}]` | HTTPRoute rules, e.g. path matches and filters |
| server.networkPolicy.enabled | bool | `false` | Create a NetworkPolicy for the server pods. It always allows the port `http`; ingress to the other ports is denied |
| server.networkPolicy.ingressFrom | list | `[]` | Peers allowed to reach the port `http`, in the NetworkPolicy `from` format, e.g. the namespace of the Ingress controller. Rendered with `tpl`. Empty allows all sources. A peer list also limits Prometheus scraping `/metrics` and the Helm test pod: add them |
| server.networkPolicy.egress.enabled | bool | `false` | Restrict egress traffic. Allows DNS, the PostgreSQL port (`postgres.port`, to any destination), the model server on port 8080 (with `models.enabled`) and `extraEgress` |
| server.networkPolicy.egress.extraEgress | list | `[]` | Additional egress rules, in the NetworkPolicy `egress` format, e.g. for the SSO provider, Immich and external AI readers. Rendered with `tpl` |
| server.autoscaling.enabled | bool | `false` | Specifies whether a Horizontal Pod Autoscaler should be created for the server. Needs the metrics server and `ReadWriteMany` `persistence.data` or an `existingClaim`. Requires at least one of the two utilization targets |
| server.autoscaling.minReplicas | int | `2` | Minimum number of replicas |
| server.autoscaling.maxReplicas | int | `4` | Maximum number of replicas |
| server.autoscaling.targetCPUUtilizationPercentage | int | `80` | Target average CPU utilization in percent. Empty disables the CPU metric |
| server.autoscaling.targetMemoryUtilizationPercentage | string | `""` | Target average memory utilization in percent. Empty disables the memory metric |
| server.autoscaling.behavior | object | `{}` | Scaling behavior of the HorizontalPodAutoscaler |
| server.podDisruptionBudget.enabled | bool | `false` | Create a PodDisruptionBudget for the server. Useful with 2+ replicas |
| server.podDisruptionBudget.minAvailable | string | `""` | Minimum number of available pods, e.g. `1`. Takes precedence over `maxUnavailable` if set. Empty is unset; `0` is a valid value |
| server.podDisruptionBudget.maxUnavailable | int | `1` | Maximum number of unavailable pods, used if `minAvailable` is not set. `0` blocks voluntary evictions, which makes node drains wait until the pod is moved manually |
| server.resources | object | `{"limits":{"cpu":"2","memory":"1Gi"},"requests":{"cpu":"100m","memory":"256Mi"}}` | CPU and memory requests and limits of the container. Not measured: the requests are the idle usage seen in the compose setup, the limits leave room for uploads and exports. See [Value shapes](#value-shapes) |
| server.startupProbe | object | `{"failureThreshold":120,"httpGet":{"path":"/health/live","port":"http"},"periodSeconds":5,"timeoutSeconds":5}` | Startup probe configuration. `null` disables the probe. The server migrates the database before it listens, so the probe allows 10 minutes. See [Value shapes](#value-shapes) |
| server.livenessProbe | object | `{"httpGet":{"path":"/health/live","port":"http"},"periodSeconds":10,"timeoutSeconds":5}` | Liveness probe configuration. `null` disables the probe. See [Value shapes](#value-shapes) |
| server.readinessProbe | object | `{"httpGet":{"path":"/health/ready","port":"http"},"periodSeconds":10,"timeoutSeconds":5}` | Readiness probe configuration. `null` disables the probe. See [Value shapes](#value-shapes) |
| server.env | object | `{}` | Additional environment variables as a map of variable name to a value, or to a Kubernetes `valueFrom` object, e.g. `MY_SECRET: {secretKeyRef: {name: my-secret, key: my-key}}`. An entry replaces the chart's variable of the same name. Use it for every `UMSEITIG_*` setting without its own key, e.g. `UMSEITIG_MAX_FILE_MB` |
| server.envFrom | list | `[]` | Additional environment variables from ConfigMaps or Secrets, using the Kubernetes `envFrom` list syntax |
| server.volumes | list | `[]` | Additional volumes, using the Kubernetes `volumes` syntax |
| server.volumeMounts | list | `[]` | Additional volume mounts, using the Kubernetes `volumeMounts` syntax |
| server.tmpSizeLimit | string | `"1Gi"` | Size limit of the `emptyDir` mounted at `/tmp`. Not measured. Empty for no limit |
| server.nodeSelector | object | `{}` | Node labels for pod assignment |
| server.tolerations | list | `[]` | Tolerations for pod assignment |
| server.affinity | object | `{}` | Affinity rules for pod assignment |
| server.topologySpreadConstraints | list | `[]` | Topology spread constraints for pod assignment |
| server.priorityClassName | string | `""` | Priority class name of the pod |
| server.terminationGracePeriodSeconds | int | `30` | Seconds the pod gets to shut down before it is killed |
| server.initContainers | list | `[]` | Additional init containers, using the Kubernetes `initContainers` syntax. The list is rendered with `tpl` |

### Worker

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| worker.podAnnotations | object | `{}` | Annotations to add to the worker pod |
| worker.podLabels | object | `{}` | Labels to add to the worker pod |
| worker.podSecurityContext | object | `{"fsGroup":1000,"fsGroupChangePolicy":"OnRootMismatch"}` | Pod-level security context. Runs as UID and GID `1000` like the image; `fsGroup` makes the data volume writable for that user. See [Value shapes](#value-shapes) |
| worker.securityContext | object | `{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsGroup":1000,"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}}` | Container-level security context. The root filesystem is read-only: the worker writes to the mounted volumes and `/tmp` only. See [Value shapes](#value-shapes) |
| worker.networkPolicy.enabled | bool | `false` | Create a NetworkPolicy for the worker pod. The worker has no Service: it allows no ingress at all |
| worker.networkPolicy.egress.enabled | bool | `false` | Restrict egress traffic. Allows DNS, the PostgreSQL port (`postgres.port`, to any destination), the model server on port 8080 (with `models.enabled`) and `extraEgress` |
| worker.networkPolicy.egress.extraEgress | list | `[]` | Additional egress rules, in the NetworkPolicy `egress` format, e.g. for Immich and external AI readers. Rendered with `tpl` |
| worker.resources | object | `{"limits":{"cpu":"2","memory":"3Gi"},"requests":{"cpu":"250m","memory":"1280Mi"}}` | CPU and memory requests and limits of the container. The worker decodes large scans, so it asks for more memory: the request is the steady state, the limit leaves room for the peaks of large exports. The CPU limit is not measured. See [Value shapes](#value-shapes) |
| worker.startupProbe | string | `nil` | Startup probe configuration. `null` disables the probe. The default is `null`: the worker has no Service and the liveness probe tolerates the wait for migrations. See [Value shapes](#value-shapes) |
| worker.livenessProbe | object | `{"exec":{"command":["umseitig","worker","--check-heartbeat"]},"failureThreshold":3,"initialDelaySeconds":60,"periodSeconds":30,"timeoutSeconds":10}` | Liveness probe configuration. `null` disables the probe. It runs `umseitig worker --check-heartbeat`, which fails if the worker has not beaten for a while. See [Value shapes](#value-shapes) |
| worker.readinessProbe | string | `nil` | Readiness probe configuration. `null` disables the probe. The default is `null`: the worker has no Service. See [Value shapes](#value-shapes) |
| worker.env | object | `{}` | Additional environment variables as a map of variable name to a value, or to a Kubernetes `valueFrom` object, e.g. `MY_SECRET: {secretKeyRef: {name: my-secret, key: my-key}}`. An entry replaces the chart's variable of the same name, e.g. `UMSEITIG_IMPORT_POLLING: "true"` for import folders on NFS or SMB |
| worker.envFrom | list | `[]` | Additional environment variables from ConfigMaps or Secrets, using the Kubernetes `envFrom` list syntax |
| worker.volumes | list | `[]` | Additional volumes, using the Kubernetes `volumes` syntax |
| worker.volumeMounts | list | `[]` | Additional volume mounts, using the Kubernetes `volumeMounts` syntax |
| worker.tmpSizeLimit | string | `"2Gi"` | Size limit of the `emptyDir` mounted at `/tmp`, where the worker decodes large scans. Not measured. Empty for no limit |
| worker.nodeSelector | object | `{}` | Node labels for pod assignment |
| worker.tolerations | list | `[]` | Tolerations for pod assignment |
| worker.affinity | object | `{}` | Affinity rules for pod assignment. Empty with a `ReadWriteOnce` data volume places the worker on the node of a server pod |
| worker.topologySpreadConstraints | list | `[]` | Topology spread constraints for pod assignment |
| worker.priorityClassName | string | `""` | Priority class name of the pod |
| worker.terminationGracePeriodSeconds | int | `120` | Seconds the pod gets to finish the current job after `SIGTERM` before it is killed |
| worker.initContainers | list | `[]` | Additional init containers, using the Kubernetes `initContainers` syntax. The list is rendered with `tpl` |

### Models

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| models.enabled | bool | `true` | Deploy the model server and make it the default AI reader of the app. The first start downloads about 5.6 GB. `false` runs without AI reading |
| models.image.repository | string | `"ghcr.io/ggml-org/llama.cpp"` | Container image repository of the model server |
| models.image.pullPolicy | string | `"IfNotPresent"` | Image pull policy of the model server |
| models.image.tag | string | `"server-v1.2.0"` | Image tag of the model server. The tag selects the build: `server-v…` runs on a CPU, `server-vulkan-v…` on an Intel or AMD GPU and `server-cuda-v…` on an NVIDIA GPU. A GPU also needs `resources.limits`, usually `runtimeClassName` and `extraArgs` |
| models.model.url | string | `"https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/gemma-4-E4B-it-Q4_K_M.gguf"` | URL of the model file (`--model-url`), pinned to a commit |
| models.model.mmprojUrl | string | `"https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/bfc15c382204943c3a8fff0c750b94ae2364d7a3/mmproj-F16.gguf"` | URL of the multimodal projector file that lets the model read images (`--mmproj-url`), pinned to a commit |
| models.model.alias | string | `"gemma-4-e4b"` | Model name the app sends in its requests (`--alias` and `UMSEITIG_MODEL_NAME`) |
| models.model.contextSize | int | `16384` | Context size in tokens (`-c`) |
| models.extraArgs | list | `[]` | Additional arguments of the model server, e.g. `--n-gpu-layers` and `99` for a GPU |
| models.apiKey | object | not set | Key the model server requires (`LLAMA_API_KEY`) and the server and the worker send as a bearer token (`UMSEITIG_MODEL_API_KEY`). `/health` stays public. Without it any pod that reaches the Service can use the model. See [Value shapes](#value-shapes) |
| models.runtimeClassName | string | `""` | Runtime class of the model pod, e.g. `nvidia` for an NVIDIA GPU |
| models.podAnnotations | object | `{}` | Annotations to add to the model pod |
| models.podLabels | object | `{}` | Labels to add to the model pod |
| models.podSecurityContext | object | `{"fsGroup":1000,"fsGroupChangePolicy":"OnRootMismatch"}` | Pod-level security context. Runs as UID and GID `1000`; `fsGroup` makes the model cache writable for that user. See [Value shapes](#value-shapes) |
| models.securityContext | object | `{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsGroup":1000,"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}}` | Container-level security context. The root filesystem is read-only: the server writes to the model cache and `/tmp` only. See [Value shapes](#value-shapes) |
| models.service.port | int | `8080` | Service port. The model server listens on `8080` |
| models.service.annotations | object | `{}` | Annotations to add to the Service |
| models.networkPolicy.enabled | bool | `false` | Create a NetworkPolicy for the model pods. It always allows the port `http` from the server and the worker pods |
| models.networkPolicy.ingressFrom | list | `[]` | Further peers allowed to reach the port `http`, in the NetworkPolicy `from` format. Rendered with `tpl` |
| models.networkPolicy.egress.enabled | bool | `false` | Restrict egress traffic. Allows DNS and `extraEgress` |
| models.networkPolicy.egress.extraEgress | list | `[]` | Additional egress rules, in the NetworkPolicy `egress` format, e.g. for Hugging Face, where the model downloads on the first start. Rendered with `tpl` |
| models.resources | object | `{"limits":{"cpu":"4","memory":"12Gi"},"requests":{"cpu":"2","memory":"8Gi"}}` | CPU and memory requests and limits of the container. Not measured in Kubernetes: the memory limit is the 12 GB of the compose setup, the model and its image encoder take about 6 GB. The thread count of llama.cpp comes from `limits.cpu`. For a GPU add the device under `limits`, e.g. `nvidia.com/gpu: 1`. See [Value shapes](#value-shapes) |
| models.startupProbe | object | `{"failureThreshold":720,"httpGet":{"path":"/health","port":"http"},"periodSeconds":10,"timeoutSeconds":5}` | Startup probe configuration. `null` disables the probe. The first start downloads the model, so the probe allows 2 hours. See [Value shapes](#value-shapes) |
| models.livenessProbe | object | `{"failureThreshold":5,"httpGet":{"path":"/health","port":"http"},"periodSeconds":30,"timeoutSeconds":5}` | Liveness probe configuration. `null` disables the probe. See [Value shapes](#value-shapes) |
| models.readinessProbe | object | `{"httpGet":{"path":"/health","port":"http"},"periodSeconds":10,"timeoutSeconds":5}` | Readiness probe configuration. `null` disables the probe. See [Value shapes](#value-shapes) |
| models.env | object | `{}` | Additional environment variables as a map of variable name to a value, or to a Kubernetes `valueFrom` object, e.g. `MY_SECRET: {secretKeyRef: {name: my-secret, key: my-key}}`. An entry replaces the chart's variable of the same name |
| models.envFrom | list | `[]` | Additional environment variables from ConfigMaps or Secrets, using the Kubernetes `envFrom` list syntax |
| models.volumes | list | `[]` | Additional volumes, using the Kubernetes `volumes` syntax |
| models.volumeMounts | list | `[]` | Additional volume mounts, using the Kubernetes `volumeMounts` syntax |
| models.tmpSizeLimit | string | `"1Gi"` | Size limit of the `emptyDir` mounted at `/tmp`. Not measured. Empty for no limit |
| models.nodeSelector | object | `{}` | Node labels for pod assignment, e.g. `nvidia.com/gpu.present: "true"` |
| models.tolerations | list | `[]` | Tolerations for pod assignment |
| models.affinity | object | `{}` | Affinity rules for pod assignment |
| models.topologySpreadConstraints | list | `[]` | Topology spread constraints for pod assignment |
| models.priorityClassName | string | `""` | Priority class name of the pod |
| models.terminationGracePeriodSeconds | int | `30` | Seconds the pod gets to shut down before it is killed |
| models.initContainers | list | `[]` | Additional init containers, using the Kubernetes `initContainers` syntax. The list is rendered with `tpl` |

## Tests

`scripts/check-chart.sh` runs for every `ci/*-values.yaml`: `helm lint --strict`, `helm template` (no Helm hook except the test pod, no External Secrets Operator resources) and `kubeconform` for the Kubernetes versions of `KUBERNETES_VERSIONS`. It then checks that `values.schema.json` and this README are up to date, and runs the helm-unittest tests. Run it locally with `KUBERNETES_VERSIONS="1.35.0 1.36.0 1.37.0" scripts/check-chart.sh`; it needs helm with the plugins [helm-unittest](https://github.com/helm-unittest/helm-unittest) and [helm-values-schema-json](https://github.com/losisin/helm-values-schema-json) in the versions of `.github/workflows/ci.yaml`, `helm-docs`, `kubeconform` and `jq`. After changing `values.yaml`, regenerate the schema with `helm schema -f charts/umseitig/values.yaml -o charts/umseitig/values.schema.json` from the repository root, and this README with `helm-docs --chart-search-root charts --sort-values-order file --sort-sections-order file`.

The kind job in CI installs the chart with `ci/base-values.yaml` and the image of the previous commit (the current one if the previous commit has no such chart), uploads a generated JPEG with `ci/smoke.sh`, upgrades to the current image, checks that the photo and its file are still there and runs `helm test`.
