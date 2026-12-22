# umseitig

![Version: 0.1.0](https://img.shields.io/badge/Version-0.1.0-informational?style=flat-square) ![Type: application](https://img.shields.io/badge/Type-application-informational?style=flat-square) ![AppVersion: edge](https://img.shields.io/badge/AppVersion-edge-informational?style=flat-square)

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

The chart needs an external PostgreSQL (`postgres.host`) and a storage class with `ReadWriteMany` for the default `persistence.data`. Set `persistence.data.accessModes` to `ReadWriteOnce` otherwise.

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
| persistence.data.accessModes | list | `["ReadWriteMany"]` | Access modes of the PersistentVolumeClaim. `ReadWriteMany` lets the server and the worker run on different nodes. Without it the worker is placed on the node of a server pod |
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
| postgres.sslMode | string | `""` | TLS mode of the database connection (libpq `sslmode`), one of `disable`, `allow`, `prefer`, `require`, `verify-ca` and `verify-full`. Empty uses `require`. Set `disable` for a database without TLS |
| postgres.caSecretKeyRef | object | `{"key":"","name":""}` | Secret with the CA certificate (PEM) of the database server, as `name` and `key` (default `ca.crt`). Required for `verify-ca`; `verify-full` without it needs a publicly trusted certificate |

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
| server.strategy | object | `{}` | Deployment update strategy. Empty uses `RollingUpdate` |
| server.podAnnotations | object | `{}` | Annotations to add to the server pods |
| server.podLabels | object | `{}` | Labels to add to the server pods |
| server.podSecurityContext | object | `{"fsGroup":1000,"fsGroupChangePolicy":"OnRootMismatch"}` | Pod-level security context. Runs as UID and GID `1000` like the image; `fsGroup` makes the data volume writable for that user. See [Value shapes](#value-shapes) |
| server.securityContext | object | `{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsGroup":1000,"runAsNonRoot":true,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}}` | Container-level security context. The root filesystem is read-only: the server writes to the mounted volumes and `/tmp` only. See [Value shapes](#value-shapes) |
| server.service.type | string | `"ClusterIP"` | Kubernetes Service type |
| server.service.port | int | `8080` | Service port. The server listens on `8080` |
| server.service.annotations | object | `{}` | Annotations to add to the Service |
| server.ingress.enabled | bool | `false` | Specifies whether an Ingress should be created. Behind ingress-nginx set `nginx.ingress.kubernetes.io/proxy-body-size: 1g` in `annotations`, because uploads are larger than the controller's default |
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
| server.networkPolicy.ingressFrom | list | `[]` | Peers allowed to reach the port `http`, in the NetworkPolicy `from` format, e.g. the namespace of the Ingress controller. Rendered with `tpl`. Empty allows all sources. The Helm test pod needs a peer here too |
| server.networkPolicy.egress.enabled | bool | `false` | Restrict egress traffic. Allows DNS, the model server on port 8080 (with `models.enabled`) and `extraEgress` |
| server.networkPolicy.egress.extraEgress | list | `[]` | Additional egress rules, in the NetworkPolicy `egress` format, e.g. for the external PostgreSQL, the SSO provider, Immich and external AI readers. Rendered with `tpl` |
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
| worker.networkPolicy.egress.enabled | bool | `false` | Restrict egress traffic. Allows DNS, the model server on port 8080 (with `models.enabled`) and `extraEgress` |
| worker.networkPolicy.egress.extraEgress | list | `[]` | Additional egress rules, in the NetworkPolicy `egress` format, e.g. for the external PostgreSQL, Immich and external AI readers. Rendered with `tpl` |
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
