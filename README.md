# Umseitig

Umseitig is a self-hosted web app that imports scanned paper photos together with their backs, reads what is written on them with local AI, lets people review the result, and exports the photos to Immich or to disk.

Status: under development, no release yet.

License: Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).

Support: Umseitig is maintained by one person in spare time. Issues are read, but answers can take a while.

## Quick start

You need Docker with Compose.

```sh
mkdir data import export
chown 1000:1000 data import export
cp .env.example .env
```

Run `chown` with `sudo` if you are not root. With rootless Docker or Podman, skip the `chown` and set `UMSEITIG_UID=0` and `UMSEITIG_GID=0` in `.env` instead: root inside the container is your own user on the host, so the files stay yours.

Put a secret key into `.env` (`UMSEITIG_SECRET_KEY`, create one with `openssl rand -base64 32`) and set `UMSEITIG_BASE_URL` to the address you open in the browser. For plain-HTTP use on a LAN this must be `UMSEITIG_BASE_URL=http://<address>:8080`, otherwise login silently fails. Then start it:

```sh
docker compose up -d
```

Open the base URL (by default http://localhost:8080) and create the first admin account.

The container runs as UID/GID 1000 (change with `UMSEITIG_UID`/`UMSEITIG_GID`) with a read-only root filesystem. `data` holds the database and photos, `import` is the folder scanned photos are read from, `export` is where exports to disk are written.

To import scans, open Import and choose Start listening, then scan into `import/<username>/` (or to the WebDAV address given in `.env.example`) while the session runs. Files that arrive without a running session become photos without an album. A file that cannot be imported is moved to `import/_error/` with a `.txt` file next to it that gives the reason.

## Development

To keep photos out of commits, install the guard as a pre-commit hook (needs `file`): `ln -s ../../scripts/check-no-photos.sh .git/hooks/pre-commit`.
