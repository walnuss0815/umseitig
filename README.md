# Umseitig

Umseitig is a self-hosted web app that imports scanned paper photos together with their backs, reads what is written on them with local AI, lets people review the result, and exports the photos to Immich or to disk.

License: Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Place names come from [GeoNames](https://www.geonames.org/) (CC BY 4.0, changed: filtered and converted to SQLite, see NOTICE).

Support: Umseitig is maintained by one person in spare time. Issues are read, but answers can take a while.

## Features

### Getting scans in

- **Import with listening sessions and pairing:** scan into a folder per user while a session listens; front and back are paired in scan order, in two-page files or as fronts only, and an envelope can come first. [Scan an envelope](docs/user-guide.md#scan-an-envelope), [scanner settings](docs/user-guide.md#scanner-settings)
- **Import check:** every warning (odd count, blank front, a back that looks like a photo, a missing back) has a way out: swap, shift, no back, attach a back, discard. Whole loads are confirmed or discarded in bulk. [Import check](docs/user-guide.md#import-check)
- **Web upload:** upload from a computer or a phone, and add a back with the phone camera. [Upload from a phone](docs/user-guide.md#upload-from-a-phone)
- **Automatic crop:** the app finds the photo on the scanner background, straightens it and cuts the background away. The original file is never changed, and uncertain crops are listed under "Needs crop check". [Rotate and crop](docs/user-guide.md#rotate-and-crop)

### Library and editing

- **Navigation:** Photos, Albums, Tags, Places and Review (with the number of photos waiting) in the sidebar; on a phone Photos, Albums, Review and More. The photo page and the review screen fit the screen. [User guide](docs/user-guide.md)
- **Dates the way you write them** (`14.6.74`, `Sommer 74`, `ca. 1960`, `1960er`, `Weihnachten 74`); approximate dates are marked as such. Edit descriptions, names and places, rotate, crop, and change several photos at once. [Photos and dates](docs/user-guide.md#photos-and-dates)
- **Places:** the place field lists matches while you type, your own places first, and takes pasted coordinates. Your own places have other names (aliases), a map picker sets the point, and renaming or moving a place can update its photos. [Places](docs/user-guide.md#places), [Map](docs/operations.md#map)
- **Albums and tags:** albums with a period, a place and notes, free tags, and bulk editing. [Albums and tags](docs/user-guide.md#albums-and-tags)
- **History and conflicts:** every change is listed with who made it and can be undone, also a whole bulk edit; two people editing the same photo get a clear question instead of a silent overwrite. [History, undo and conflicts](docs/user-guide.md#history-undo-and-conflicts)
- **Trash:** deleted photos stay for 30 days and can be restored. [Trash](docs/user-guide.md#trash)
- **Duplicates and quality rating:** scans that look like the same photo are listed to merge or keep, every scan is rated by sharpness, resolution and exposure, and a filter in the library lists scans worth redoing. [Duplicates and rescans](docs/user-guide.md#duplicates-and-rescans)
- **Keyboard shortcuts** on the photo page, the review and the import check, with a fixed number per suggestion type, and a layout that works on a phone from 360 px. [Keyboard shortcuts](docs/user-guide.md#keyboard-shortcuts)

### AI reading and review

- **Two readers and a review:** a vision model reads the backs, captions, printed date stamps and envelope notes and suggests names, dates, places and descriptions. Nothing is saved without a review: accept, edit or ignore each suggestion, or accept all, with the keyboard or with swipes on a phone. The bundled model runs on your own machine; any server that speaks the OpenAI API can be a second reader. [Review AI suggestions](docs/user-guide.md#review-ai-suggestions), [AI models](docs/operations.md#ai-models)
- **Place matching:** a place the AI reads is matched to your own places and their other names, and found in a GeoNames-based database, including old names such as Breslau for Wrocław. [Place database](docs/operations.md#place-database)

### Export

- **Export with metadata:** every exported photo is a JPEG with its caption, date, place and tags written into the file. [Export](docs/user-guide.md#export)
- **ZIP, folder and Immich targets:** download a photo or a ZIP, send an album or a selection to a folder, or send it to Immich, and follow the run on the Exports page. Immich albums get the album's description, period, place and notes. [Send to Immich](docs/user-guide.md#send-to-immich), [where each field ends up](docs/user-guide.md#where-each-field-ends-up), [Immich target](docs/operations.md#immich)

### Running it

- **Single sign-on (OIDC)** with roles from groups. [Single sign-on](docs/operations.md#single-sign-on-oidc)
- **Docker Compose or Kubernetes:** one container with SQLite or PostgreSQL, or a separate worker on Kubernetes with the Helm chart. [Install on Kubernetes](docs/operations.md#install-on-kubernetes)
- **Metrics and health checks:** Prometheus metrics behind a bearer token, liveness and readiness endpoints. [Monitoring](docs/operations.md#monitoring)
- **Backup, restore and update** described step by step for Docker Compose with SQLite and for Kubernetes with PostgreSQL. [Backup](docs/operations.md#backup), [restore](docs/operations.md#restore), [update](docs/operations.md#update)

## Quick start

You need Docker with Compose and a checkout of a release (the latest is listed at https://github.com/walnuss0815/umseitig/releases).

```sh
git clone https://github.com/walnuss0815/umseitig
cd umseitig
git checkout v<version>
mkdir data import export
sudo chown 1000:1000 data import export
cp .env.example .env
chmod 600 .env
```

Set `UMSEITIG_SECRET_KEY` (create one with `openssl rand -base64 32`) and `UMSEITIG_BASE_URL` (the address you open in the browser) in `.env`, then start it and open the URL:

```sh
docker compose up -d
```

Details: [Operations guide](docs/operations.md). Using the app: [User guide](docs/user-guide.md), including the [scanner settings](docs/user-guide.md#scanner-settings).

## Development

To keep photos out of commits, install the guard as a pre-commit hook (needs `file`): `ln -s ../../scripts/check-no-photos.sh .git/hooks/pre-commit`.

### Development environment

With [Nix](https://nixos.org) (flakes enabled) every tool for development, tests and the CI checks is in the dev shell: `direnv allow` (with [nix-direnv](https://github.com/nix-community/nix-direnv), which caches the shell) or `nix develop`. It does not include Docker; the Immich tests and `kind` need a running Docker. The shell uses the nixpkgs revision from `flake.lock`, whose Playwright browsers must match the `@playwright/test` version in `frontend/package.json`: a Renovate PR that bumps `@playwright/test` stays red in the `flake` CI job (`nix flake check`) until `nix flake update` is run on its branch, and that only helps once nixpkgs has packaged that Playwright version; without it the e2e tests find no browser. To run e2e in two checkouts at once, give one of them another port pair: `E2E_PORT_BASE=18765 pnpm e2e` (default 8765; it uses the port and the next one).

Without Nix you need Python 3.14, [uv](https://docs.astral.sh/uv/), Node.js 24, pnpm 10, ExifTool, PostgreSQL (`psql`, for the Postgres tests), Playwright's Chromium (`npx playwright install chromium`) and, for the checks of the workflows and the Helm chart, actionlint, ShellCheck, Trivy, Helm, kubeconform, kind, kubectl and jq.

CI scans the repository, the Helm chart and the image with Trivy (`trivy.yaml`; `bash scripts/test-trivy-gate.sh` tests the policy) and fails on a fixable HIGH or CRITICAL finding. An accepted exception goes into `.trivyignore.yaml` with a reason (`statement`), the affected package (`purls`, with version) and an `expired_at` date.

The frontend pins pnpm through `packageManager` in `frontend/package.json`. `frontend/.npmrc` turns off pnpm's switch to that version, so a different pnpm 10 works too.

Run the backend suite in parallel with `pytest -n 4` (with PostgreSQL every worker uses its own database `<name>_gw0`, `<name>_gw1`, …, created on demand). Every backend test has a 120 s limit (`timeout` in `backend/pyproject.toml`); raise it for a slow test with `@pytest.mark.timeout(300)`.
