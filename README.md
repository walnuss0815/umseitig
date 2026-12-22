# Umseitig

Umseitig is a self-hosted web app that imports scanned paper photos together with their backs, reads what is written on them with local AI, lets people review the result, and exports the photos to Immich or to disk.

Status: under development. Releases: not yet; `edge` images are built from main.

License: Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Place names come from [GeoNames](https://www.geonames.org/) (CC BY 4.0, changed: filtered and converted to SQLite, see NOTICE).

Support: Umseitig is maintained by one person in spare time. Issues are read, but answers can take a while.

## Quick start

You need Docker with Compose.

```sh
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

The frontend pins pnpm through `packageManager` (10.33.0). `frontend/.npmrc` turns off pnpm's switch to that version, so a different pnpm 10 works too.

Run the backend suite in parallel with `pytest -n 4` (with PostgreSQL every worker uses its own database `<name>_gw0`, `<name>_gw1`, …, created on demand). Every backend test has a 120 s limit (`timeout` in `backend/pyproject.toml`); raise it for a slow test with `@pytest.mark.timeout(300)`.
