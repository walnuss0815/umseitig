# Operations guide

This guide is for the person who installs and runs Umseitig: install, settings, backup, restore, update, AI models, single sign-on and monitoring. How to use the app is in the [User guide](user-guide.md).

Umseitig runs as one container (the app and its worker, with SQLite or PostgreSQL) or, on Kubernetes, as separate server and worker pods with PostgreSQL. The Compose file also starts a model server for the AI reading.

## Install with Docker Compose

You need Docker with Compose, about 10 GB of free disk space for the image and the AI model, and a place for your photos.

1. Get the files of a release, not of the head of `main`, which can be ahead of the published image. The releases are listed at https://github.com/walnuss0815/umseitig/releases. Clone the repository and check out the release, or download `compose.yaml` and `.env.example` (and `webdav.yml` for the optional WebDAV server) of that tag into an empty folder.

   ```sh
   git clone https://github.com/walnuss0815/umseitig
   cd umseitig
   git checkout v<version>
   ```

2. Create the folders and the settings file:

   ```sh
   mkdir data import export
   sudo chown 1000:1000 data import export
   cp .env.example .env
   chmod 600 .env
   ```

   `data` holds the database and the photos, `import` is the folder scanned photos are read from, `export` is the folder that folder targets write to.

   The container runs as UID/GID 1000 (change with `UMSEITIG_UID` and `UMSEITIG_GID`) with all capabilities dropped and a read-only root filesystem, so it cannot bypass file permissions: `data`, `import` and `export` must be owned by the user it runs as. With rootful Docker that is 1000, hence the `chown` (without `sudo` if you are root). With rootless Docker or Podman, skip the `chown` and set `UMSEITIG_UID=0` and `UMSEITIG_GID=0` in `.env` instead: root inside the container is your own user on the host, so the files stay yours.

3. Open `.env` and set two values (see [Settings](#settings)):

   - `UMSEITIG_SECRET_KEY`: create one with `openssl rand -base64 32`. **Keep it with your backups**, see [Backup](#backup).
   - `UMSEITIG_BASE_URL`: the address you open in the browser. For plain HTTP on a LAN this must be `UMSEITIG_BASE_URL=http://<address>:8080`, otherwise login silently fails.

4. Start it:

   ```sh
   docker compose up -d
   ```

   The first start downloads about 5.6 GB for the AI model, see [AI models](#ai-models). The app works meanwhile. To run without the model, see [Run without the model](#run-without-the-model) and start with `docker compose up -d umseitig` instead.

5. Open the base URL (by default http://localhost:8080) and create the [first admin](#first-admin).

If `docker compose ps` shows the container restarting, read why with `docker compose logs umseitig`. The usual reasons: `UMSEITIG_SECRET_KEY` is empty or shorter than 32 characters (a validation error that names `secret_key`), or `/data is not writable for UID 1000` (the folders have the wrong owner, see step 2).

Run every `docker compose` command of this guide in the folder with `compose.yaml`: Compose names the installation after that folder.

Behind a reverse proxy, set `UMSEITIG_TRUSTED_PROXIES` to the proxy's address, and use an https `UMSEITIG_BASE_URL`. Without it every client shares the proxy's address, so failed logins from anyone slow down logins for everyone. Let the proxy accept request bodies of a whole upload: the web upload sends all files of one upload in one request (so a front and its back are paired), and Umseitig accepts up to 50 times `UMSEITIG_MAX_FILE_MB` per request (15000 MB by default). Set the proxy's body size to at least that value (nginx: `client_max_body_size 15000m;`), or the proxy's smaller limit is the upload limit. The Helm chart docs suggest the same `15000m`. A proxy that refuses a body answers 413, and the upload page then says that the proxy's limit is too low; over the app's own limit it says the upload limit set for the server is exceeded.

Building the image from source (`docker compose up -d --build`) needs BuildKit (the default in current Docker) and internet access: the build downloads and checks the rotation model from huggingface.co.

### First admin

Open the base URL: the setup screen creates the first admin account. Alternatively create it on the command line (only works while there are no users):

```sh
docker compose exec umseitig umseitig create-admin --username <name> --display-name <name>
```

It asks for the password, or reads `UMSEITIG_ADMIN_PASSWORD`. Further users are added by the admin in the app, or sign in through [single sign-on](#single-sign-on-oidc).

## Settings

All settings are environment variables in `.env`, listed with an explanation in `.env.example`. Every setting also accepts a `_FILE` variant that reads the value from a file, for example for Docker secrets. The most important ones:

| Variable | Meaning |
|---|---|
| `UMSEITIG_SECRET_KEY` | Encrypts the stored export target keys. Required. A different key makes them unreadable. |
| `UMSEITIG_BASE_URL` | The address users open. Needed for login cookies and for single sign-on. |
| `UMSEITIG_TRUSTED_PROXIES` | Addresses of reverse proxies whose `X-Forwarded-*` headers are trusted. |
| `UMSEITIG_DATABASE_URL` | Empty: SQLite in `/data`. Or a PostgreSQL URL such as `postgresql+psycopg://user:password@host/dbname`. |
| `UMSEITIG_STABLE_SECONDS` | A scan is imported this long (10 s by default) after it stops changing. |
| `UMSEITIG_IMPORT_POLLING` | `true` on NFS or SMB mounts and Kubernetes volumes, where file change events do not arrive. |
| `UMSEITIG_UID`, `UMSEITIG_GID` | The user the container runs as, see [Install](#install-with-docker-compose). |
| `UMSEITIG_METRICS_TOKEN` | Turns on `/metrics`, see [Monitoring](#monitoring). |
| `UMSEITIG_MODEL_URL`, `UMSEITIG_MODEL_NAME` | The bundled AI reader, see [AI models](#ai-models). |

## Scanner and import folders

To import scans, an editor opens Import and chooses "Start listening" ("Zuhören starten"), then scans into `import/<username>/` while the session runs (the app creates the folder when the account is created); see [Scan an envelope](user-guide.md#scan-an-envelope). Files that arrive without a running session become photos without an album. The scanner settings are in the [User guide](user-guide.md#scanner-settings).

- A scan is imported about 10 seconds after it stops changing (`UMSEITIG_STABLE_SECONDS`). Raise it for slow network shares or scanners.
- The app notices new files at once and checks every folder once a minute. Where it notices nothing (NFS or SMB mounts, Kubernetes volumes), set `UMSEITIG_IMPORT_POLLING=true`; it then checks every `UMSEITIG_POLL_SECONDS` (3 by default).
- A file that cannot be imported is moved to `import/_error/` with a `.txt` file next to it that gives the reason.
- The scanner can write over the network. Start the optional WebDAV server with `docker compose --profile webdav up -d` and set `WEBDAV_USERNAME` and `WEBDAV_PASSWORD` (a bcrypt hash, see `.env.example`). The scanner location is `http://<host>:6065/<username>`. The WebDAV user can read and write every user's import folder over plain HTTP: use it only on a trusted LAN.
- The original file is never changed. The app straightens and crops the scans on its own; where it is not sure, the photo is listed under "Needs crop check" ("Zuschnitt prüfen") in the library. When you update from a version without automatic crop, the first start checks every existing scan and renders most previews again, which takes a while in the background on a big library; photos cropped by hand are left alone.

## Install on Kubernetes

The chart `charts/umseitig` runs the server and the worker as separate Deployments. No chart repository is published: install from a checkout of the repository. Every value is described in the [chart README](../charts/umseitig/README.md).

You need:

- Kubernetes 1.28 or newer and Helm.
- An external PostgreSQL (CI tests version 18), with an empty database and a user that owns it. The password must be URL-safe.
- A data volume: a storage class with `ReadWriteMany`, or `ReadWriteOnce` (then the worker runs on the node of the server pod).
- A secret key: `openssl rand -base64 48`. Keep it with your backups.

1. Create the Secret with the key and the database password:

   ```sh
   kubectl create secret generic umseitig-secrets \
     --from-literal=secret-key="$(openssl rand -base64 48)" \
     --from-literal=db-password='<database password>'
   ```

2. Write `values.yaml`:

   ```yaml
   baseUrl: https://umseitig.example.com
   secretKey:
     secretKeyRef:
       name: umseitig-secrets
       key: secret-key
   postgres:
     host: umseitig-db-rw
     sslMode: require
     username:
       value: umseitig
     password:
       secretKeyRef:
         name: umseitig-secrets
         key: db-password
   persistence:
     data:
       size: 50Gi
       accessModes: [ReadWriteOnce]
   trustedProxies: 10.0.0.0/8
   server:
     env:
       UMSEITIG_IMPORT_POLLING: "true"
     ingress:
       enabled: true
       className: nginx
       hosts:
         - host: umseitig.example.com
           paths:
             - path: /
               pathType: Prefix
   worker:
     env:
       UMSEITIG_IMPORT_POLLING: "true"
   ```

   `sslMode: require` encrypts the connection to PostgreSQL without checking the server. Use `disable` for a database without TLS (otherwise the server pod fails with "server does not support SSL"), or `verify-full` with `caSecretKeyRef` to check the certificate (see the chart README).

   Use an `httpRoute` instead of the `ingress` for the Gateway API. Both workloads need the same settings, so set `env` in both. Behind ingress-nginx also set `nginx.ingress.kubernetes.io/proxy-body-size: 15000m` in `server.ingress.annotations` (50 times the default `UMSEITIG_MAX_FILE_MB`; see [Install with Docker Compose](#install-with-docker-compose) for the reasoning). Set `models.enabled: false` to run without the AI model server, see [AI models](#ai-models).

3. Install from a checkout of a release, not of the head of `main` (the releases are listed at https://github.com/walnuss0815/umseitig/releases). Save `values.yaml` inside the clone, or pass its path to `-f`:

   ```sh
   git clone https://github.com/walnuss0815/umseitig
   cd umseitig
   git checkout v<version>
   helm install umseitig ./charts/umseitig -f values.yaml
   ```

4. Wait until the pods are ready (`kubectl get pods -w`), open the address and create the [first admin](#first-admin) on the setup screen, or run `kubectl exec -it deploy/umseitig-server -- umseitig create-admin --username <name> --display-name <name>`.

Scanned files get into the cluster through the web upload (a phone or computer browser). Folder import works too: the worker watches `/import/<username>/`, which is an `emptyDir` of the worker pod unless you enable `persistence.import` (then share it between server and worker with `ReadWriteMany`). With `UMSEITIG_IMPORT_POLLING=true` the worker also notices files that arrive over NFS or are copied in with `kubectl cp`.

The name of the Deployments is `<release>-umseitig`, or just the release name if it already contains `umseitig`. This guide uses the release name `umseitig`, so the Deployments are `umseitig-server` and `umseitig-worker` and the data volume claim is `umseitig-data`.

## Backup

A backup has three parts. Without all of them a restore is incomplete.

1. **The data folder or volume** with the originals (`originals/`), the previews (`previews/`, they can be rebuilt, but are included for a fast restore) and, with SQLite, the database file `umseitig.db`.
2. **The PostgreSQL database**, if you use one.
3. **The secret key** (`.env` with `UMSEITIG_SECRET_KEY`, or the Secret with `secretKey`). Without the same key the stored Immich keys and other target keys cannot be decrypted; you would enter them again. Keep the key apart from the backup if you store the backup somewhere you do not trust.

The `export` folder holds results that can be made again, and `import` holds files that are not imported yet; they are not part of this backup.

Stop the app while you copy. A running app writes the database (SQLite uses a write-ahead log) and adds files, so a copy made meanwhile can be inconsistent: a photo in the database without its file, or the reverse.

### Backup with Docker Compose and SQLite

Run this in the folder with `compose.yaml`:

```sh
docker compose stop umseitig
mkdir -p backup
docker compose run --rm --no-deps -T --entrypoint sh umseitig \
  -c 'cd /data && tar -cpf - $(ls -A | grep -v "^tmp$")' > backup/data.tar
cp -p .env backup/env
for f in compose.override.yaml ca.pem webdav.yml; do [ -f "$f" ] && cp -p "$f" backup/; done
docker compose images > backup/versions.txt
docker compose start umseitig
```

The `tar` runs inside the container as the user that owns the files, so it needs no `sudo` and keeps the ownership. It names the entries of `/data` one by one and leaves out `tmp`; an archive of the folder itself (`.`) could not be restored on a volume whose root belongs to root. Check that the archive is complete (`tar -tf backup/data.tar > /dev/null && echo ok` prints `ok`); a full disk leaves a cut-off file. Copy the `backup` folder to another machine or disk. It contains the secret key (`env`): keep it private.

The `for` line keeps what you changed next to `compose.yaml`, if it exists: `compose.override.yaml` (a GPU, other ports), the CA file for Immich (`ca.pem`, see [Immich](#immich)) and the WebDAV settings (`webdav.yml`). `versions.txt` records the image version that made the backup.

With PostgreSQL (`UMSEITIG_DATABASE_URL` set) the data folder holds no database. Dump it after the `docker compose stop`, before the `start`, with the client of your PostgreSQL (`-Fc` writes the compressed custom format that `pg_restore` reads), and check the dump:

```sh
pg_dump -Fc -h <host> -U <user> <database> > backup/umseitig.dump
pg_restore -f /dev/null backup/umseitig.dump && echo ok
```

### Backup with Kubernetes and PostgreSQL

Note the version first: `helm list` shows the chart and image version of the installation. Keep it with the backup, a restore uses the same version.

The server and the worker write files and database rows one after the other, so stop both for the backup, and wait until their pods are gone:

```sh
kubectl scale deploy/umseitig-server deploy/umseitig-worker --replicas=0
kubectl wait --for=delete pod -l 'app.kubernetes.io/instance=umseitig,app.kubernetes.io/component in (server,worker)' --timeout=5m
```

With `server.autoscaling.enabled` switch the autoscaler off first, or it scales the server up again.

Start the [helper pods](#helper-pods), then dump the database (`-Fc` writes the compressed custom format, which `pg_restore` reads), copy the data volume, and check both:

```sh
kubectl exec umseitig-pg-tools -- pg_dump -Fc > umseitig.dump
kubectl exec umseitig-data-copy -- sh -c 'cd /data && tar -cpf - $(ls -A | grep -v "^tmp$")' > data.tar
tar -tf data.tar > /dev/null && echo ok
kubectl exec -i umseitig-pg-tools -- pg_restore -f /dev/null < umseitig.dump && echo ok
```

Both checks print `ok`. Then remove the helper pods and start the app again:

```sh
kubectl delete pod umseitig-pg-tools umseitig-data-copy
kubectl scale deploy/umseitig-server deploy/umseitig-worker --replicas=1
```

Store the secret key as well, from your password manager or from the Secret: `kubectl get secret umseitig-secrets -o jsonpath='{.data.secret-key}' | base64 -d`. Keep the output private.

#### Helper pods

Two temporary pods do the work while the server and the worker are down. `umseitig-pg-tools` runs the PostgreSQL client tools as user 999; its connection settings, including the password from the Secret, are environment variables of the pod, so no password appears on a command line. `umseitig-data-copy` mounts the data claim and runs as the user of the app (1000, `fsGroup` 1000), so files it writes get the owner the app needs. Both run as non-root with the `RuntimeDefault` seccomp profile and no capabilities, which a namespace with the "restricted" Pod Security level accepts. If your database needs a different `sslMode` or CA, set `PGSSLMODE` and `PGSSLROOTCERT` in the first pod to match.

```sh
IMAGE=$(kubectl get deploy/umseitig-server -o jsonpath='{.spec.template.spec.containers[0].image}')
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: umseitig-pg-tools
spec:
  securityContext:
    runAsUser: 999
    runAsGroup: 999
    runAsNonRoot: true
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: pg
      image: postgres:18
      command: [sleep, "3600"]
      env:
        - {name: PGHOST, value: umseitig-db-rw}
        - {name: PGUSER, value: umseitig}
        - {name: PGDATABASE, value: umseitig}
        - name: PGPASSWORD
          valueFrom: {secretKeyRef: {name: umseitig-secrets, key: db-password}}
      securityContext:
        allowPrivilegeEscalation: false
        capabilities: {drop: [ALL]}
---
apiVersion: v1
kind: Pod
metadata:
  name: umseitig-data-copy
spec:
  securityContext:
    runAsUser: 1000
    runAsGroup: 1000
    runAsNonRoot: true
    fsGroup: 1000
    fsGroupChangePolicy: OnRootMismatch
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: copy
      image: $IMAGE
      command: [sleep, "3600"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities: {drop: [ALL]}
      volumeMounts: [{name: data, mountPath: /data}]
  volumes:
    - name: data
      persistentVolumeClaim: {claimName: umseitig-data}
EOF
kubectl wait --for=condition=Ready pod/umseitig-pg-tools pod/umseitig-data-copy --timeout=5m
```

Use the same values as in your `values.yaml` for the host, user, database and Secret keys if they differ from the ones in this guide.

## Restore

Restore onto an empty installation: a new folder or cluster, with no photos in it. Restoring over a running installation is not supported. Restore with the same version that made the backup (the image tag in `compose.yaml`, the chart version of `helm list`), then [update](#update) as a separate step.

**Use the same secret key as the backup.** With another key everything restores, but the stored target keys (Immich) cannot be decrypted. Admin → Export targets (Verwaltung → Exportziele) still lists the target, but "Test connection" ("Verbindung testen") and every export to it fail with "The saved key cannot be read. Enter the API key again." ("Der gespeicherte Schlüssel ist nicht lesbar. Gib den API-Schlüssel noch einmal ein."). Edit the target and enter its key again; nothing else is lost. Folder targets have no key and are not affected.

### Restore with Docker Compose and SQLite

1. In a fresh folder, get `compose.yaml` (and `.env.example`) as in [Install](#install-with-docker-compose), at the version of the backup (`backup/versions.txt`), and create the folders with the right owner:

   ```sh
   mkdir data import export
   sudo chown 1000:1000 data import export
   ```

   (Rootless Docker or Podman: skip the `chown`, as in the install.)

2. Put the saved `.env` and the files you kept next to `compose.yaml` in place:

   ```sh
   cp /path/to/backup/env .env
   chmod 600 .env
   for f in compose.override.yaml ca.pem webdav.yml; do [ -f "/path/to/backup/$f" ] && cp -p "/path/to/backup/$f" .; done
   ```

3. Extract the data, as the container user, so the files get the right owner:

   ```sh
   docker compose run --rm --no-deps -T --entrypoint tar umseitig \
     -C /data -xpf - < /path/to/backup/data.tar
   ```

4. If the address you open in the browser changed, set `UMSEITIG_BASE_URL` in `.env` to the new one. Start it, and check that it is ready:

   ```sh
   docker compose up -d
   docker compose ps
   ```

   Use `docker compose up -d umseitig` if you [run without the model](#run-without-the-model).

Do not start the app before step 3: it would create an empty database next to the restored files. With PostgreSQL, restore the dump into an empty database before the first start (step 3 then extracts only the files): `pg_restore --no-owner -d <database> /path/to/backup/umseitig.dump`.

Check the result: sign in, open a photo, and open Admin → Export targets (Verwaltung → Exportziele) and use "Test connection" ("Verbindung testen") on each target. If you import one new file and change a photo's date, the restore is complete.

### Restore with Kubernetes and PostgreSQL

Restore into a new namespace. In the namespace of the old installation `helm uninstall` keeps the data claim (`umseitig-data`) on purpose: delete it first (`kubectl delete pvc umseitig-data`) when you are sure nothing needs it, or the restore would mix old and restored files.

1. Create an empty database and a user for it, as in [Install on Kubernetes](#install-on-kubernetes), and the Secret with the **saved** secret key instead of a new one:

   ```sh
   kubectl create secret generic umseitig-secrets \
     --from-literal=secret-key='<saved secret key>' \
     --from-literal=db-password='<database password>'
   ```

2. Check out the version of the backup (`git checkout v<version>` in your clone, and the same `values.yaml`), install the chart, then stop the app at once, before it can write anything, and wait until the pods are gone:

   ```sh
   helm install umseitig ./charts/umseitig -f values.yaml
   kubectl scale deploy/umseitig-server deploy/umseitig-worker --replicas=0
   kubectl wait --for=delete pod -l 'app.kubernetes.io/instance=umseitig,app.kubernetes.io/component in (server,worker)' --timeout=5m
   ```

3. Start the [helper pods](#helper-pods). Reset the database schema, which the first start may have filled, and restore the dump into it:

   ```sh
   kubectl exec umseitig-pg-tools -- psql -v ON_ERROR_STOP=1 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
   kubectl exec -i umseitig-pg-tools -- pg_restore --no-owner --exit-on-error -d umseitig < umseitig.dump
   ```

4. Extract the data into the volume, remove the helper pods and scale up:

   ```sh
   kubectl exec -i umseitig-data-copy -- tar -C /data -xpf - < data.tar
   kubectl delete pod umseitig-pg-tools umseitig-data-copy
   kubectl scale deploy/umseitig-server deploy/umseitig-worker --replicas=1
   ```

5. Wait for the pods, then check as for Compose: sign in, open a photo, test the export targets, run `helm test umseitig`. To move to a newer version, [update](#update) now.

## Update

**Back up first**, see [Backup](#backup). A new version migrates the database when it starts. There is no way back across a migration: an older version cannot read the migrated database. To go back, restore the backup with the older image.

Docker Compose, from a checkout. Check out the release you want, not the head of `main`; the releases are listed at https://github.com/walnuss0815/umseitig/releases:

```sh
git fetch --tags
git checkout v<version>
docker compose pull
docker compose up -d
```

Use `docker compose up -d --build` to build the image from source instead of pulling it, and `docker compose up -d umseitig` if you [run without the model](#run-without-the-model). Check afterwards with `docker compose ps` that the container is healthy; the database is migrated when it has started. The image tag in `compose.yaml` is `1`: the newest 1.x release, so an update never crosses a major version by itself. `edge` is built from the main branch for people who want the newest changes; use `1.0.0` style tags to pin an exact release. A new major release changes the tag in `compose.yaml` by hand (in the release pull request), release-please does not.

The first update to a version with AI reading downloads about 5.6 GB in the new `models` service and uses up to 12 GB of memory (`UMSEITIG_MODELS_MEM_LIMIT`). The bundled reader is enabled at once, and the whole library is queued for reading one time, which takes long on a CPU. To update without it, see [Run without the model](#run-without-the-model) before you start.

After updating from an `edge` image from before album descriptions were sent to Immich, add the `album.update` permission to existing Immich API keys, see [Immich](#immich); until then, photos of albums whose description must change fail with "The API key may not do this in Immich. Check its permissions."

Kubernetes:

```sh
git fetch --tags
git checkout v<version>
helm upgrade umseitig ./charts/umseitig -f values.yaml --wait --timeout 15m
```

The server migrates the database under a lock when it starts; the worker waits for it. The old server pods turn unready once the new pod has migrated, and their requests go to the new pods. For a migration that takes longer than 10 minutes, raise `server.startupProbe.failureThreshold`. The [chart README](../charts/umseitig/README.md#upgrades) has the details. `helm rollback` restores the old pods, not the old database: restore the backup to go back.

## AI models

Umseitig reads the writing on the backs of photos, captions and printed date stamps on the fronts, and the notes on envelopes with a vision model, and offers the result as suggestions. The model runs on your own machine: `docker compose up -d` also starts the `models` service (llama.cpp with Gemma 4 E4B, Q4), and the photos never leave your network. The rotation check runs inside the app with onnxruntime, whose telemetry is switched off (`ORT_DISABLE_TELEMETRY=1`, set in the code, the image, Compose and the chart).

The first start downloads about 5.6 GB into the `models` volume (the files are pinned to a commit of the model repository). The app works meanwhile; Admin → AI (Verwaltung → KI) shows "downloading" and "loading" with a progress value, and jobs wait until the model is ready. Reading is slow on a CPU (minutes per image) and runs after imports, previews and exports.

The `models` service has no key unless `UMSEITIG_MODEL_API_KEY` is set, and must not be published to the internet: the Compose file does not publish its port, and it sits on a network of its own that only the app shares. It is limited to 12 GB of memory (`UMSEITIG_MODELS_MEM_LIMIT`) and 512 processes.

Results of a general model on handwriting are often wrong in detail, so nothing is saved without a review, and dates are never saved automatically unless an admin turns that on.

### Check the downloaded files

llama.cpp cannot check a hash itself. To check the downloaded files, run `sha256sum` on them in the `models` volume (`cache/` inside it):

```sh
docker compose run --rm --no-deps --entrypoint sh models -c 'sha256sum /tmp/cache/*.gguf'
```

Expected: `gemma-4-E4B-it-Q4_K_M.gguf` `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87`, `mmproj-F16.gguf` `ddf46c21d7078e95338cfc22306b19b276a29a5ad089023449dd54d4b6170a51`.

### Run without the model

Before the first start, remove the `#` in front of these two lines in `.env` and leave the values empty, and start only the app service:

```sh
UMSEITIG_MODEL_URL=
UMSEITIG_MODEL_NAME=
```

```sh
docker compose up -d umseitig
```

Naming the service starts only the app. A plain `docker compose up -d` starts all services, so use the same command on every update. Then Admin → AI shows no reader, and you can add one later.

### Faster: a GPU

Put an override next to `compose.yaml` as `compose.override.yaml`, which Compose reads by itself.

Intel (and AMD) GPU with Vulkan, `GID` being the group of `/dev/dri/renderD128` (`stat -c %g /dev/dri/renderD128`):

```yaml
services:
  models:
    image: ghcr.io/ggml-org/llama.cpp:server-vulkan-v1.2.0
    devices: ["/dev/dri:/dev/dri"]
    group_add: ["GID"]
    environment:
      LLAMA_ARG_N_GPU_LAYERS: "99"
```

NVIDIA GPU with the NVIDIA Container Toolkit installed:

```yaml
services:
  models:
    image: ghcr.io/ggml-org/llama.cpp:server-cuda-v1.2.0
    environment:
      LLAMA_ARG_N_GPU_LAYERS: "99"
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: 1
              capabilities: [gpu]
```

On Kubernetes see the chart README, section "Model server".

### Another model server

Admin → AI takes up to two readers, each an address ending in `/v1`, a model name and an optional key, for any server that speaks the OpenAI API (llama.cpp, Ollama, vLLM, LM Studio, Jan). Saving needs the model name exactly as the server lists it, and enabling needs a passed vision check (a typed word on a generated image, which the model must read). Two readers from different model families let you compare their answers. The reader that comes from `UMSEITIG_MODEL_URL` and `UMSEITIG_MODEL_NAME` (its optional key is `UMSEITIG_MODEL_API_KEY`) skips the vision check: the bundled model is known to read images. Saving it in the app makes it an ordinary reader, which needs the check to be enabled again. A reading that failed for a passing reason (a timeout, an HTTP error, an oversized answer) is made again the next time photos are analysed; an answer outside the schema twice in a row is kept as it is. An address outside your network (not localhost, a private address, a `.local` name or a single-word host name; a name is resolved when the reader is saved and counts as outside if any of its addresses is public) needs a confirmation that photos will leave your network.

Some servers can also forward requests to cloud models: Jan and similar apps list them next to local ones (the names often contain groq, openai, deepseek, kimi and so on). Admin → AI warns when the server offers one. Pick a local model by name: a wrongly typed name must not send your photos to a cloud provider. For reading old German script (Kurrent, Sütterlin) a specialised model as the second reader may do better than a general one.

To run the real-model test on your own scans (it prints only measurements): `UMSEITIG_TEST_MODEL_URL=http://127.0.0.1:8080/v1 pytest tests/test_ai_real_model.py -s` in `backend`, with `UMSEITIG_TEST_BACKS_DIR` naming a folder of back scans and a `back_text.md` with the typed text (`## <file name>` above each text).

## Place database

Place lookup (including historical names such as Breslau for Wrocław) reads a SQLite file built from GeoNames. The "Places" workflow (`.github/workflows/places.yaml`, run by hand and monthly) publishes it as a release asset `places-YYYY-MM-DD.sqlite` together with its sha256. Images are built with that asset through the build arguments `PLACES_URL` and `PLACES_SHA256`:

```sh
docker build --build-arg PLACES_URL=<asset url> --build-arg PLACES_SHA256=<sha256> .
```

The defaults of these arguments in the `Dockerfile` pin the asset shipped with the image; CI image builds pass no arguments and rely on them. After each places release, update `PLACES_URL` and `PLACES_SHA256` there. While both are empty, which is the case until the first release exists, the image has no place database and lookups find nothing: the server and the worker log a warning at start, `no place database at <path> (UMSEITIG_PLACES_DB)`. To get the file, run the "Places" workflow once and download its release asset (or build one with `backend/scripts/build_places.py`, which the workflow runs), then either rebuild the image with the two build arguments or mount the file and point `UMSEITIG_PLACES_DB` at it (default `/app/data/places.sqlite`). The warning goes away once the file exists.

Saved place names without coordinates are completed in the background: the worker runs one pass (`places.backfill`) at the first start and again after a custom place is created, gets an alias or changes its name or aliases. The pass only queues lookups and, with a reader enabled, the question which custom place a name means; every result is a suggestion that someone accepts in the review.

## Map

The place picker ("Pick on map", "Auf der Karte wählen") shows a map next to its search and coordinate fields. It is drawn in the browser with [MapLibre GL JS](https://maplibre.org/) from vector tiles. Admins switch it on or off and set the style addresses under Admin → Map (Verwaltung → Karte): one style for the light and one for the dark theme, each the address of a MapLibre `style.json` starting with `https://`. The defaults are the OpenFreeMap styles `https://tiles.openfreemap.org/styles/liberty` and `https://tiles.openfreemap.org/styles/dark`.

- **Privacy:** the browser, not the server, loads the style, tiles, glyphs and sprites from the hosts named in the style. Those hosts learn the visitor's IP address and, by the tiles asked for, the area of the map that is viewed. Nothing else is sent, and the picker loads nothing before it opens. Switch the map off to avoid this; the picker then still searches places and takes coordinates.
- **OpenFreeMap** needs no key and has no limit for normal use, but no service level either. Map data is © OpenMapTiles, © OpenStreetMap contributors; the map shows this attribution.
- **Self-hosted tiles:** run your own tile server (for example [OpenFreeMap](https://github.com/hyperknot/openfreemap), Protomaps or a tileserver with OpenMapTiles data) and put the addresses of its styles under Admin → Map. The style must be reachable from the browsers of your users and must allow cross-origin requests. Addresses with `http://`, with a user name or password, or with spaces are refused.
- **No map without WebGL2:** a browser without WebGL2, a style that cannot be loaded, or the switch off all show the note "The map is not available here" and the search and coordinate fields.
- **Content-Security-Policy:** Umseitig sets none today. If you add one in front of it, allow the hosts of the style, tiles, glyphs and sprites in `connect-src` (the map fetches the sprite images and decodes them with `createImageBitmap`, so `img-src` is not needed), and `worker-src 'self'` (the map worker is part of the app and loaded from a file, so `blob:` is not needed).

## Export targets

Every exported photo is a JPEG with its caption, date, place and tags written into the file (ExifTool is part of the image). The album is not written into the file; it decides the folder of a folder target and the Immich album, and its description, period, place and notes become the Immich album's description. Admins add targets under Admin → Export targets (Verwaltung → Exportziele) and set the file name pattern (`{date}_{number}.jpg` by default) and the description template under Admin → Export settings (Verwaltung → Export-Einstellungen). How editors use them is in the [User guide](user-guide.md#export).

- A target that has been used for an export cannot be deleted, only disabled. Each target sends up to 4 photos at once ("parallel exports", 1 to 8, set per target).
- **Folder** targets write to `export/<subfolder>/<album>/` and never overwrite a file. `./export` on the host must be owned by the user the container runs as (see [Install](#install-with-docker-compose)). "Test connection" ("Verbindung testen") tells when the folder is missing or not writable. The folder inside the container is `/export` (`UMSEITIG_EXPORT_DIR`); a target cannot leave it.

### Immich

Add an Immich target with the server address and an API key. Immich 3 and 4 are supported. Create the key in Immich (Account Settings, API Keys) with the permissions `asset.upload`, `album.read`, `album.create`, `album.update` and `albumAsset.create`; "Test connection" ("Verbindung testen") lists what is missing. Photos belong to the Immich user who owns the key.

> **Upgrade note:** after updating Umseitig, add `album.update` to every existing Immich API key that a target uses. A key made for an earlier version lacks it: photos for an album whose description, period, place or notes must change then fail with `immich_forbidden` ("The API key may not do this in Immich. Check its permissions."). Nothing is lost; retry them on the Exports page once the key is extended. "Test connection" reports the missing permission.

- Photos are filed into the Immich album named like the Umseitig album (an own album of that name is reused). Photos without an album are not added to any Immich album. The album's description, period, place and notes become the Immich album's description and replace it when they differ, also a text edited in Immich; empty fields leave it alone.
- A photo Immich already has (same file) is not uploaded again. If somebody moved that photo to Immich's trash, Immich would still answer an upload with that trashed photo, so Umseitig reports it as failed (`immich_in_trash`): restore it in Immich, or delete it there for good, then retry it on the Exports page.
- Immich shows places from the GPS position (its own reverse geocoding); the place name written into the file is not used by Immich. Where every field ends up is listed in the [User guide](user-guide.md#where-each-field-ends-up).
- An HTTPS address with a certificate from your own CA fails with `immich_tls_failed`. Mount the CA file into the container (for example `./ca.pem:/ca.pem:ro` under `volumes:` in `compose.yaml`) and set `SSL_CERT_FILE=/ca.pem` in `.env`. That replaces the built-in list of CAs for all outgoing HTTPS connections of Umseitig.
- The key is stored encrypted with `UMSEITIG_SECRET_KEY`, see [Backup](#backup).

## Single sign-on (OIDC)

Umseitig can sign users in through any OpenID Connect provider (authorization code flow with PKCE). Set `UMSEITIG_BASE_URL`, `UMSEITIG_OIDC_ISSUER`, `UMSEITIG_OIDC_CLIENT_ID` and `UMSEITIG_OIDC_CLIENT_SECRET` (or `UMSEITIG_OIDC_CLIENT_SECRET_FILE`) as described in `.env.example`, and register `<UMSEITIG_BASE_URL>/api/v1/auth/oidc/callback` as the redirect URI. The issuer must use https; plain http is accepted only for localhost.

- Roles come from the groups claim (default `groups`, which the default scopes ask for): `UMSEITIG_OIDC_ADMIN_GROUPS` beats `UMSEITIG_OIDC_EDITOR_GROUPS` beats `UMSEITIG_OIDC_VIEWER_GROUPS`. The role is recomputed at every sign-in. Without viewer groups everyone who signs in is a viewer; with them, a user in none of the groups is refused. If the ID token has no groups, the provider's userinfo endpoint is asked.
- A user is identified by the provider and its subject, never by name or email: an OIDC user is not linked to a local password user, and gets a username derived from `preferred_username` or the email (with a short suffix if it is taken).
- Roles are recomputed at every sign-in from the groups, so a role changed in the user list is overwritten at the user's next sign-in. With no group lists configured at all, everyone is a viewer and that includes users whose role you raised by hand.
- Email addresses are shown but never used to find or link a user, and Umseitig sends no mail.
- Many providers do not send groups by default. Keycloak needs a groups mapper on the client (added to the ID token) and Microsoft Entra ID needs the groups claim enabled in the token configuration; Entra sends group object IDs, so list those as the group names. Change the requested scopes with `UMSEITIG_OIDC_SCOPES` if the provider rejects `groups` (for example `openid profile email`), and the claim name with `UMSEITIG_OIDC_GROUPS_CLAIM`.
- The authorization code appears in the access log of the callback request (`/api/v1/auth/oidc/callback?code=…`). It is single-use and useless without the browser's state cookie, but keep such logs private.
- On an empty database the first sign-in must be an admin; it creates the first user, so the setup page is not needed.
- The last active admin keeps the admin role even if their groups no longer grant it (a warning is logged), so a provider change cannot lock everyone out.
- Sign-in with OIDC ends with the normal Umseitig session; signing out only ends that session, not the one at the provider.

To allow only OIDC, an admin who signed in through OIDC switches off local login under Admin → Sign-in (Verwaltung → Anmeldung) (`PUT /api/v1/settings/auth` with `{"local_login": false}`). That page also shows the provider and a warning when the last admin kept the admin role against the groups. It is refused for a password session, and while it is off the server refuses password login, setup, and creating users or resetting passwords; existing sessions stay. The switch has no effect while OIDC is not configured. If the provider is unreachable or misconfigured, recover in two steps (prefix with `docker compose exec umseitig`): run `umseitig admin enable-local-login` to allow password login again, then sign in with a user that has a password. If there is none, set one with `umseitig admin reset-password <username>` (it asks for the password twice; refused for OIDC users, and it ends that user's sessions), or create a local admin with `umseitig admin create-admin --force --username <name> --display-name <name>` (works although users exist; the password comes from the prompt or `UMSEITIG_ADMIN_PASSWORD`). On Kubernetes use `kubectl exec -it deploy/umseitig-server -- …`.

## Monitoring

`umseitig serve` runs the web app and the worker in one container (SQLite or PostgreSQL). To run them separately (for example on Kubernetes) use PostgreSQL and start `umseitig serve --no-worker` and `umseitig worker`; both refuse to start with SQLite (exit code 2). The worker waits until the database is at the head revision, so a migration Job (`umseitig migrate`) can run first; `serve` migrates at startup, and concurrent migrations on PostgreSQL are serialised by an advisory lock. The worker stops cleanly on SIGTERM and SIGINT.

- A folder export of 500 scans of 10×15 cm at 600 dpi peaked at about 1.3 GiB for the whole worker with 4 parallel exports and about 2.2 GiB with 8 (about 0.5 GiB with 1; decoding runs in separate processes, and each parallel export holds one scan). Lower "parallel exports" on a target to save memory; the Helm chart asks for 1280Mi for the worker.
- `GET /health/live`: the process is up. `GET /health/ready`: the database is reachable and at the head revision, and `data/tmp` is writable.
- The worker writes a heartbeat every 15 seconds. `umseitig worker --check-heartbeat` exits 0 if a worker on this host wrote one in the last 2 minutes, for an exec liveness probe.
- `GET /metrics` serves Prometheus metrics, but only when `UMSEITIG_METRICS_TOKEN` is set: without a token it answers 404 (disabled); with one it requires `Authorization: Bearer <token>`. It reports requests by method, route template and status class, request durations, jobs by type and state (types the code does not know are grouped as `other`), age of the oldest queued job, photos (total, visible, trashed), sides by kind, import sessions and export items by state, and the worker heartbeat age. They contain no names, texts, file names, user names or ids. Scraping runs a few `COUNT` queries each time; keep the scrape interval at 30 s or more on large libraries.
- Alert suggestion: `umseitig_job_oldest_queued_age_seconds > 600` for 10 minutes means the worker is down or stuck (a due job has been waiting for over 10 minutes).

## Third-party software

The same list is in [NOTICE](../NOTICE) and on the About page of the app.

- [GeoNames](https://www.geonames.org/), CC BY 4.0: the place database (changed: filtered and converted to SQLite).
- [tinylens/image-orientation-small](https://huggingface.co/tinylens/image-orientation-small), Apache-2.0: the rotation model in the image, used unchanged.
- [ONNX Runtime](https://github.com/microsoft/onnxruntime), MIT: runs the rotation model inside the app.
- [ExifTool](https://exiftool.org/), Artistic-1.0 or GPL-1.0+: writes the metadata of exported photos. It is the unmodified Debian package `libimage-exiftool-perl` (see `/usr/share/doc/libimage-exiftool-perl/copyright` in the image). Umseitig runs it as a separate program and does not link to it.
- [llama.cpp](https://github.com/ggml-org/llama.cpp), MIT: the official image runs as the separate `models` container, not part of the Umseitig image.
- [Gemma 4 E4B](https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF) (GGUF files by unsloth), Apache-2.0 ([Gemma terms](https://ai.google.dev/gemma/docs/gemma_4_license)): downloaded by the `models` container on first start, not part of the Umseitig image.
- [MapLibre GL JS](https://github.com/maplibre/maplibre-gl-js), BSD-3-Clause: draws the map of the place picker in the browser; map data © OpenMapTiles, © OpenStreetMap contributors is shown on the map.
- [hacdias/webdav](https://github.com/hacdias/webdav), MIT: the optional `webdav` profile runs its official image as a separate container.
