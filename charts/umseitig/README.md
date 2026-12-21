# Umseitig Helm chart

Installs Umseitig with the app and the worker as separate Deployments, a migration job for upgrades and, optionally, a bundled llama.cpp model server.

| Part | Kind | Command |
|---|---|---|
| `app` | Deployment, `Recreate`, one replica (more only with `ReadWriteMany`) | `umseitig serve --no-worker`, startup and liveness probe `/health/live` (the startup probe allows 10 minutes for a migration lock wait), readiness probe `/health/ready` |
| `worker` | Deployment, 1 replica, `Recreate` | `umseitig worker`, exec liveness probe `umseitig worker --check-heartbeat` (every 30 s, 10 s timeout), `worker.terminationGracePeriodSeconds` 120 |
| `migrate` | Job, `pre-upgrade` hook | `umseitig migrate` |
| `models` | Deployment, Service, PVC (optional, on by default) | llama.cpp server with the model cache on a volume |

On the first install the app migrates the empty database when it starts. On every upgrade the hook job migrates the database before the new pods start.

- `helm upgrade --wait` also waits for the hook job. Pass a `--timeout` longer than the slowest migration (the job itself stops after 15 minutes); the default of 5 minutes is enough for small libraries.
- **Rolling back after a migration is not supported.** `helm rollback` restores the old pods, but not the old database schema. Back up the database before an upgrade, and restore it to go back.
- The job takes `migrate.resources`, `migrate.nodeSelector` and `migrate.tolerations`.
- The `pre-upgrade` hook runs before the chart's own resources are updated, so the job reads the **old** Secret. When a release changes `secret.databaseUrl` (or the key of an `existingSecret`), do that in a separate upgrade first and change the image afterwards.
- The default image is `ghcr.io/walnuss0815/umseitig:edge`, a moving tag, so `image.pullPolicy` defaults to `Always` for it and to `IfNotPresent` for any other tag. `image.digest` (`sha256:...`) pins the image and renders `repository@digest`; the tag is then ignored.

## Install

The chart needs an external PostgreSQL. SQLite does not work with a separate worker, and `values.schema.json` rejects anything but a PostgreSQL URL. [CloudNativePG](https://cloudnative-pg.io/) is the usual choice; the Bitnami PostgreSQL chart also works. With CloudNativePG, the cluster's `<cluster>-app` Secret holds the credentials; build the URL as `postgresql+psycopg://<user>:<password>@<cluster>-rw:5432/<database>`.

```sh
helm install umseitig charts/umseitig \
  --set baseUrl=https://umseitig.example.com \
  --set secret.secretKey="$(openssl rand -base64 32)" \
  --set secret.databaseUrl='postgresql+psycopg://umseitig:<password>@umseitig-db-rw:5432/umseitig'
```

Keep the secret key: it encrypts the stored Immich keys, and a new one makes them unreadable. Prefer `secret.existingSecret` over values on the command line. The Secret needs the keys `secret-key` and `database-url`, and optionally `oidc-client-secret` and `metrics-token`.

Open the service (or the ingress) and create the first admin on the setup screen, or run `umseitig create-admin` in the app pod.

### Recovery

Run the admin commands in the app pod. The Deployment is `<release>-umseitig-app`, or `<release>-app` if the release name already contains `umseitig`:

```sh
# turn local login back on, e.g. after OIDC was set up wrongly and locks everybody out
kubectl exec -it deploy/<release>-umseitig-app -- umseitig admin enable-local-login
kubectl exec -it deploy/<release>-umseitig-app -- umseitig admin reset-password <username>
# an admin account without the setup screen; --force when users already exist
kubectl exec -it deploy/<release>-umseitig-app -- umseitig admin create-admin --username <name> --display-name <name> --force
```

The commands read `UMSEITIG_ADMIN_PASSWORD` or ask for the password twice.

## Storage

- `/data` (originals, previews, temporary uploads) is a PVC shared by the app and the worker. With `ReadWriteMany` the pods can run on any node. With the default `ReadWriteOnce` the worker has a pod affinity to the app pod, so both run on the same node; set `app.nodeSelector` instead of `worker.nodeSelector` to pin them. The PVC carries `helm.sh/resource-policy: keep`, so `helm uninstall` leaves the photos in place.
- `/import` (watched folders) and `/export` (folder targets) use `import.existingClaim` or `import.hostPath`, and `export.existingClaim` or `export.hostPath`. Without one of them the folder is an `emptyDir`, which is private to each pod and lost on restart; uploads through the web interface do not need it. The pods run as UID/GID 1000 and `fsGroup` 1000, which does not apply to `hostPath`: the host folder must be writable for that user.
- The root file system is read-only. `/tmp` is an `emptyDir`; uploads are spooled to `/data/tmp`.

## Model server

On by default: the chart starts the server (`models.enabled=false` runs without it) and sets `UMSEITIG_MODEL_URL` (`http://<release>-models:8080/v1`) and `UMSEITIG_MODEL_NAME` (`models.alias`) on the app, the worker and the migrate job. The app uses it as its default AI reader (`reader_1`), so an upgrade turns reading on at once and queues the whole library for reading once. The model (about 5.6 GB, both files pinned to a commit of the model repository through `models.model.url` and `models.model.mmprojUrl`) downloads on the first start into `models.persistence`; the model pod stays unready until then, the app works meanwhile. llama.cpp cannot check a hash itself; the files in the cache volume should have these sha256: `gemma-4-E4B-it-Q4_K_M.gguf` `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87`, `mmproj-F16.gguf` `ddf46c21d7078e95338cfc22306b19b276a29a5ad089023449dd54d4b6170a51`. Plan for up to 12 GiB of memory (`models.resources`). On a CPU, expect reading to be slow.

| Variant | `models.variant` | Image tag | GPU |
|---|---|---|---|
| CPU | `cpu` | `server-<release>` | none |
| Vulkan (Intel, AMD) | `vulkan` | `server-vulkan-<release>` | request the device plugin's resource under `models.resources.limits` |
| CUDA (NVIDIA) | `cuda` | `server-cuda-<release>` | `nvidia.com/gpu: 1` under `models.resources.limits`, usually `models.runtimeClassName: nvidia` |

`models.nodeSelector`, `models.tolerations` and `models.extraArgs` (e.g. `--n-gpu-layers 99`) place the pod on a GPU node. The container runs as UID 1000 with a read-only root file system. The default request is 2 CPUs and 8 GiB of memory (`models.resources`). The server has no authentication: anything that can reach its Service can use it. `models.networkPolicy.enabled=true` adds a NetworkPolicy that lets only the app and worker pods in; it needs a CNI that enforces NetworkPolicy.

## Authentication and metrics

Set `baseUrl`, `oidc.issuer` and `oidc.clientId`, and `secret.oidcClientSecret` (the client secret is only accepted through the Secret, `oidc.*` rejects it), to enable OIDC; the redirect URI is `<baseUrl>/api/v1/auth/oidc/callback`. `oidc.adminGroups`, `oidc.editorGroups` and `oidc.viewerGroups` are comma-separated group names. `/metrics` is served only with a bearer token: set `secret.metricsToken` (for example `openssl rand -base64 32`), or put the key `metrics-token` into `secret.existingSecret`. The chart does not generate one: while none is set, `/metrics` answers 404. `metrics.serviceMonitor.enabled=true` adds a Prometheus Operator ServiceMonitor that reads the token from the Secret; rendering fails if neither a token nor an `existingSecret` is given.

**Behind an ingress, set `trustedProxies` to the proxy's address range** (e.g. the ingress controller's pod CIDR). Without it the app sees the proxy's IP for every request, so all users share one rate limit and the logs show only the proxy. With `ingress.className: nginx` the chart sets `nginx.ingress.kubernetes.io/proxy-body-size` to `ingress.proxyBodySize` (default `1g`); for other controllers raise the upload limit through `ingress.annotations`.

## Values

See [`values.yaml`](values.yaml); every value is commented. Environment variables without a value of their own go into `extraEnv`.

## Tests

CI runs `helm lint`, `helm template | kubeconform` and a kind job: it installs PostgreSQL from `ci/postgres.yaml`, installs the chart with the image of the previous commit (the current one if the previous commit has no chart), uploads a generated JPEG with `ci/smoke.sh`, upgrades to the current image and checks that the photo and its file are still there. The model server is off in the kind job, and the chart job also renders the full values (model server and NetworkPolicy on) through kubeconform.
