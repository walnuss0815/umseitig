# Umseitig

Umseitig is a self-hosted web app that imports scanned paper photos together with their backs, reads what is written on them with local AI, lets people review the result, and exports the photos to Immich or to disk.

Status: under development, no release yet.

License: Apache-2.0, see [LICENSE](LICENSE).

Support: Umseitig is maintained by one person in spare time. Issues are read, but answers can take a while.

## Quick start

You need Docker with Compose.

```sh
mkdir data import export
chown 1000:1000 data import export
cp .env.example .env
```

Put a secret key into `.env` (`UMSEITIG_SECRET_KEY`, create one with `openssl rand -base64 32`) and set `UMSEITIG_BASE_URL` to the address you open in the browser. Then start it:

```sh
docker compose up -d
```

Open the base URL (by default http://localhost:8080) and create the first admin account.

The container runs as UID/GID 1000 with a read-only root filesystem. `data` holds the database and photos, `import` is the folder scanned photos are read from, `export` is where exports to disk are written.
