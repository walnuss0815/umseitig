# Umseitig

Umseitig is a self-hosted web app that imports scanned paper photos together with their backs, reads what is written on them with local AI, lets people review the result, and exports the photos to Immich or to disk.

Status: under development. Releases: not yet; `edge` images are built from main.

License: Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Place names come from [GeoNames](https://www.geonames.org/) (CC BY 4.0, changed: filtered and converted to SQLite, see NOTICE).

Support: Umseitig is maintained by one person in spare time. Issues are read, but answers can take a while.

## Quick start

You need Docker with Compose.

```sh
mkdir data import export
chown 1000:1000 data import export
cp .env.example .env
chmod 600 .env
```

The container drops all capabilities, so it cannot bypass file permissions: `data`, `import` and `export` must be owned by the user it runs as. With rootful Docker that is UID/GID 1000, hence the `chown` (run it with `sudo` if you are not root). With rootless Docker or Podman, skip the `chown` and set `UMSEITIG_UID=0` and `UMSEITIG_GID=0` in `.env` instead: root inside the container is your own user on the host, so the files stay yours.

Put a secret key into `.env` (`UMSEITIG_SECRET_KEY`, create one with `openssl rand -base64 32`) and set `UMSEITIG_BASE_URL` to the address you open in the browser. For plain-HTTP use on a LAN this must be `UMSEITIG_BASE_URL=http://<address>:8080`, otherwise login silently fails. Then start it:

```sh
docker compose up -d
```

Open the base URL (by default http://localhost:8080) and create the first admin account. Alternatively create it on the command line (only works while there are no users): `docker compose exec umseitig umseitig create-admin --username <name> --display-name <name>`; it asks for the password, or reads `UMSEITIG_ADMIN_PASSWORD`.

Behind a reverse proxy, set `UMSEITIG_TRUSTED_PROXIES` to the proxy's address. Without it every client shares the proxy's address, so failed logins from anyone slow down logins for everyone.

To update: `git pull && docker compose pull && docker compose up -d` (or `docker compose up -d --build` to build from source). Building the image needs BuildKit (the default in current Docker, and in `docker buildx`) and internet access: the build downloads and checks the rotation model from huggingface.co.

The first update to a version with AI reading downloads about 5.6 GB in the new `models` service (the `models` volume), which uses up to 12 GB of memory (`UMSEITIG_MODELS_MEM_LIMIT`). The bundled reader is enabled at once, and the whole library is queued for reading one time, which takes long on a CPU; see "AI" below. To update without it, remove the `models` service and set `UMSEITIG_MODEL_URL=` and `UMSEITIG_MODEL_NAME=` empty in `.env` before you start.

The container runs as UID/GID 1000 (change with `UMSEITIG_UID`/`UMSEITIG_GID`) with a read-only root filesystem. `data` holds the database and photos, `import` is the folder scanned photos are read from, `export` is the folder that folder targets write to. All settings are listed in `.env.example`.

To import scans, open Import and choose Start listening, then scan into `import/<username>/` (or to the WebDAV address given in `.env.example`) while the session runs. Files that arrive without a running session become photos without an album. A scan is imported about 10 seconds after it stops changing (`UMSEITIG_STABLE_SECONDS`). The app notices new files at once and checks every folder once a minute. On NFS or SMB mounts and Kubernetes volumes, where it notices nothing, set `UMSEITIG_IMPORT_POLLING=true`. A file that cannot be imported is moved to `import/_error/` with a `.txt` file next to it that gives the reason.

### Scanner settings

Scan both sides of every photo at 600 dpi in colour, with the best JPEG quality (or a lossless format). Turn size detection on, and turn automatic rotation and skip blank pages off, so every back is kept and keeps the orientation of its front.

The app straightens and crops the scans on its own: it finds the photo on the scanner background, straightens it and cuts away the background. The original file is never changed. Where it is not sure, for example a white back on a light background, the photo is listed under "Needs crop check" in the library, and you can adjust the crop in the editor. If the crop is fine as it is, "OK as it is" takes the photo off that list.

When you update from a version without automatic crop, the first start checks every existing scan, and the previews of most of them are rendered again with the new crop. On a big library this takes a while in the background; photos you cropped by hand are left alone.

## Exporting photos

Every exported photo is a JPEG with its caption, date, place and tags written into the file (ExifTool is part of the image). The album is not written into the file: it only decides the folder of a folder target and the Immich album. The file name comes from a pattern, `{date}_{number}.jpg` by default; admins set the pattern per target and the template for the description (and its language) under Admin, Export settings.

- **Download:** the photo viewer downloads one JPEG, and the selection bar downloads up to 1000 photos as a ZIP, one folder per album.
- **Targets:** admins add targets under Admin, Export targets. Editors then send a selection (up to 5000 photos) or a whole album to a target from the library and follow the run on the Exports page. A failed photo can be retried there; a target that cannot be reached makes the run wait and try again. A target that has been used for an export cannot be deleted, only disabled. Each target sends up to 4 photos at once ("parallel exports", 1 to 8, set per target).
- **Folder:** writes to `export/<subfolder>/<album>/` and never overwrites a file. The container runs as `UMSEITIG_UID`/`UMSEITIG_GID` (1000 by default) and has no capabilities, so `./export` on the host must be owned by that user (`chown 1000:1000 export`, or with rootless Docker or Podman set both to `0` and skip the `chown`). "Test connection" tells when the folder is missing or not writable. The folder inside the container is `/export` (`UMSEITIG_EXPORT_DIR`); a target cannot leave it.
- **Immich:** see below.

### Sending photos to Immich

Admins add an Immich target in Admin, Export targets (server address and an API key). Immich 3 and 4 are supported. Create the key in Immich (Account Settings, API Keys) with the permissions `asset.upload`, `album.read`, `album.create` and `albumAsset.create`; "Test connection" lists what is missing. Photos belong to the Immich user who owns the key.

- Photos are filed into the Immich album named like the Umseitig album (an own album of that name is reused). Photos without an album are not added to any Immich album.
- A photo Immich already has (same file) is not uploaded again. If somebody moved that photo to Immich's trash, Immich would still answer an upload with that trashed photo, so Umseitig reports it as failed (`immich_in_trash`): restore it in Immich, or delete it there for good, then retry it on the Exports page.
- Immich shows places from the GPS position (its own reverse geocoding); the place name written into the file is not used by Immich.
- An HTTPS address with a certificate from your own CA fails with `immich_tls_failed`. Mount the CA file into the container (for example `./ca.pem:/ca.pem:ro` under `volumes:` in `compose.yaml`) and set `SSL_CERT_FILE=/ca.pem` in `.env`. That replaces the built-in list of CAs for all outgoing HTTPS connections of Umseitig.

## AI

Umseitig reads the writing on the backs of photos, captions and printed date stamps on the fronts, and the notes on envelopes with a vision model, and offers the result as suggestions. The model runs on your own machine: `docker compose up -d` also starts the `models` service (llama.cpp with Gemma 4 E4B, Q4), and the photos never leave your network. The rotation check runs inside the app with onnxruntime, whose telemetry is switched off (`ORT_DISABLE_TELEMETRY=1`, set in the code, the image, compose and the chart). The first start downloads about 5.6 GB into the `models` volume (the files are pinned to a commit of the model repository). The app works meanwhile; Admin → AI shows "downloading" and "loading" with a progress value, and jobs wait until the model is ready. Reading is slow on a CPU (minutes per image) and runs after imports, previews and exports.

The `models` service has no key unless `UMSEITIG_MODEL_API_KEY` is set, and must not be published to the internet: the compose file does not publish its port, and it sits on a network of its own that only the app shares. It is limited to 12 GB of memory (`UMSEITIG_MODELS_MEM_LIMIT`) and 512 processes. The model files are pinned to a commit of their Hugging Face repository. llama.cpp cannot check a hash itself; to check the downloaded files, run `sha256sum` on them in the `models` volume (`cache/` inside it). Expected: `gemma-4-E4B-it-Q4_K_M.gguf` `85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87`, `mmproj-F16.gguf` `ddf46c21d7078e95338cfc22306b19b276a29a5ad089023449dd54d4b6170a51`. Remove the `models` service and set `UMSEITIG_MODEL_URL=` and `UMSEITIG_MODEL_NAME=` empty in `.env` to run without it.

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

### Another model server

Admin → AI takes up to two readers, each an address ending in `/v1`, a model name and an optional key, for any server that speaks the OpenAI API (llama.cpp, Ollama, vLLM, LM Studio, Jan). Saving needs the model name exactly as the server lists it, and enabling needs a passed vision check (a typed word on a generated image, which the model must read). Two readers from different model families let you compare their answers. The reader that comes from `UMSEITIG_MODEL_URL` and `UMSEITIG_MODEL_NAME` (its optional key is `UMSEITIG_MODEL_API_KEY`) skips the vision check: the bundled model is known to read images. Saving it in the app makes it an ordinary reader, which needs the check to be enabled again. A reading that failed for a passing reason (a timeout, an HTTP error, an oversized answer) is made again the next time photos are analysed; an answer outside the schema twice in a row is kept as it is. An address outside your network (not localhost, a private address, a `.local` name or a single-word host name; a name is resolved when the reader is saved and counts as outside if any of its addresses is public) needs a confirmation that photos will leave your network.

Some servers can also forward requests to cloud models: Jan and similar apps list them next to local ones (the names often contain groq, openai, deepseek, kimi and so on). Admin → AI warns when the server offers one. Pick a local model by name: a wrongly typed name must not send your photos to a cloud provider. For reading old German script (Kurrent, Sütterlin) a specialised model as the second reader may do better than a general one.

Results of a general model on handwriting are often wrong in detail, so nothing is saved without a review, and dates are never saved automatically unless an admin turns that on.

To run the real-model test on your own scans (it prints only measurements): `UMSEITIG_TEST_MODEL_URL=http://127.0.0.1:8080/v1 pytest tests/test_ai_real_model.py -s` in `backend`, with `UMSEITIG_TEST_BACKS_DIR` naming a folder of back scans and a `back_text.md` with the typed text (`## <file name>` above each text).

### Place database

Place lookup (including historical names such as Breslau for Wrocław) reads a SQLite file built from GeoNames. The "Places" workflow (`.github/workflows/places.yaml`, run by hand and monthly) publishes it as a release asset `places-YYYY-MM-DD.sqlite` together with its sha256. Images are built with that asset through the build arguments `PLACES_URL` and `PLACES_SHA256`:

```sh
docker build --build-arg PLACES_URL=<asset url> --build-arg PLACES_SHA256=<sha256> .
```

The defaults of these arguments in the `Dockerfile` pin the asset shipped with the image; CI image builds pass no arguments and rely on them. After each places release, update `PLACES_URL` and `PLACES_SHA256` there. While both are empty, which is the case until the first release exists, the image has no place database and lookups simply find nothing. To use your own file, mount it and point `UMSEITIG_PLACES_DB` at it.

## Software in the image

Third-party material, the same list as in [NOTICE](NOTICE) and on the About page of the app:

- [GeoNames](https://www.geonames.org/), CC BY 4.0: the place database (changed: filtered and converted to SQLite).
- [tinylens/image-orientation-small](https://huggingface.co/tinylens/image-orientation-small), Apache-2.0: the rotation model in the image, used unchanged.
- [ONNX Runtime](https://github.com/microsoft/onnxruntime), MIT: runs the rotation model inside the app.
- [ExifTool](https://exiftool.org/), Artistic-1.0 or GPL-1.0+: writes the metadata of exported photos. It is the unmodified Debian package `libimage-exiftool-perl` (see `/usr/share/doc/libimage-exiftool-perl/copyright` in the image). Umseitig runs it as a separate program and does not link to it.
- [llama.cpp](https://github.com/ggml-org/llama.cpp), MIT: the official image runs as the separate `models` container, not part of the Umseitig image.
- [Gemma 4 E4B](https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF) (GGUF files by unsloth), Apache-2.0 ([Gemma terms](https://ai.google.dev/gemma/docs/gemma_4_license)): downloaded by the `models` container on first start, not part of the Umseitig image.
- [hacdias/webdav](https://github.com/hacdias/webdav), MIT: the optional `webdav` profile runs its official image as a separate container.

## Operations

For Kubernetes there is a Helm chart: see [`charts/umseitig/README.md`](charts/umseitig/README.md).

`umseitig serve` runs the web app and the worker in one container (SQLite or PostgreSQL). To run them separately (for example on Kubernetes) use PostgreSQL and start `umseitig serve --no-worker` and `umseitig worker`; both refuse to start with SQLite (exit code 2). The worker waits until the database is at the head revision, so a migration Job (`umseitig migrate`) can run first; `serve` migrates at startup, and concurrent migrations on PostgreSQL are serialised by an advisory lock. The worker stops cleanly on SIGTERM and SIGINT.

- A folder export of 500 scans of 10×15 cm at 600 dpi peaked at about 1.3 GiB for the whole worker with 4 parallel exports and about 2.2 GiB with 8 (about 0.5 GiB with 1; decoding runs in separate processes, and each parallel export holds one scan). Lower "parallel exports" on a target to save memory; the Helm chart asks for 1280Mi for the worker.
- `GET /health/live`: the process is up. `GET /health/ready`: the database is reachable and at the head revision, and `data/tmp` is writable.
- The worker writes a heartbeat every 15 seconds. `umseitig worker --check-heartbeat` exits 0 if a worker on this host wrote one in the last 2 minutes, for an exec liveness probe.
- `GET /metrics` serves Prometheus metrics, but only when `UMSEITIG_METRICS_TOKEN` is set: without a token it answers 404 (disabled); with one it requires `Authorization: Bearer <token>`. It reports requests by method, route template and status class, request durations, jobs by type and state (types the code does not know are grouped as `other`), age of the oldest queued job, photos (total, visible, trashed), sides by kind, import sessions and export items by state, and the worker heartbeat age. They contain no names, texts, file names, user names or ids. Scraping runs a few `COUNT` queries each time; keep the scrape interval at 30 s or more on large libraries.
- Alert suggestion: `umseitig_job_oldest_queued_age_seconds > 600` for 10 minutes means the worker is down or stuck (a due job has been waiting for over 10 minutes).

### Single sign-on (OIDC)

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

To allow only OIDC, an admin who signed in through OIDC switches off local login under Admin, Sign-in (`PUT /api/v1/settings/auth` with `{"local_login": false}`). That page also shows the provider and a warning when the last admin kept the admin role against the groups. It is refused for a password session, and while it is off the server refuses password login, setup, and creating users or resetting passwords; existing sessions stay. The switch has no effect while OIDC is not configured. If the provider is unreachable or misconfigured, recover in two steps (prefix with `docker compose exec umseitig`): run `umseitig admin enable-local-login` to allow password login again, then sign in with a user that has a password. If there is none, set one with `umseitig admin reset-password <username>` (it asks for the password twice; refused for OIDC users, and it ends that user's sessions), or create a local admin with `umseitig admin create-admin --force --username <name> --display-name <name>` (works although users exist; the password comes from the prompt or `UMSEITIG_ADMIN_PASSWORD`).

## Development

To keep photos out of commits, install the guard as a pre-commit hook (needs `file`): `ln -s ../../scripts/check-no-photos.sh .git/hooks/pre-commit`.

### Development environment

With [Nix](https://nixos.org) (flakes enabled) every tool for development, tests and the CI checks is in the dev shell: `direnv allow` (with [nix-direnv](https://github.com/nix-community/nix-direnv), which caches the shell) or `nix develop`. It does not include Docker; the Immich tests and `kind` need a running Docker. The shell uses the nixpkgs revision from `flake.lock`, whose Playwright browsers must match the `@playwright/test` version in `frontend/package.json`: a Renovate PR that bumps `@playwright/test` stays red in the `flake` CI job (`nix flake check`) until `nix flake update` is run on its branch, and that only helps once nixpkgs has packaged that Playwright version; without it the e2e tests find no browser. To run e2e in two checkouts at once, give one of them another port pair: `E2E_PORT_BASE=18765 pnpm e2e` (default 8765; it uses the port and the next one).

Without Nix you need Python 3.14, [uv](https://docs.astral.sh/uv/), Node.js 24, pnpm 10, ExifTool, PostgreSQL (`psql`, for the Postgres tests), Playwright's Chromium (`npx playwright install chromium`) and, for the checks of the workflows and the Helm chart, actionlint, ShellCheck, Trivy, Helm, kubeconform, kind, kubectl and jq.

CI scans the repository, the Helm chart and the image with Trivy (`trivy.yaml`; `bash scripts/test-trivy-gate.sh` tests the policy) and fails on a fixable HIGH or CRITICAL finding. An accepted exception goes into `.trivyignore.yaml` with a reason (`statement`), the affected package (`purls`, with version) and an `expired_at` date.

The frontend pins pnpm through `packageManager` (10.33.0). `frontend/.npmrc` turns off pnpm's switch to that version, so a different pnpm 10 works too.

Run the backend suite in parallel with `pytest -n 4` (with PostgreSQL every worker uses its own database `<name>_gw0`, `<name>_gw1`, …, created on demand). Every backend test has a 120 s limit (`timeout` in `backend/pyproject.toml`); raise it for a slow test with `@pytest.mark.timeout(300)`.
