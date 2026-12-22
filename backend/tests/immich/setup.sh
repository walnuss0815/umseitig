#!/usr/bin/env bash
# Prepares a fresh Immich for the integration test and prints an API key on stdout.
# Usage: setup.sh [base URL]   (default http://localhost:2283; needs curl and jq)
set -euo pipefail

url=${1:-http://localhost:2283}
email=admin@umseitig.test
password=umseitig-test-password

for _ in $(seq 1 150); do
  if curl -fsS --max-time 5 "$url/api/server/ping" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
[ "${ready:-0}" = 1 ] || { echo "setup.sh: $url/api/server/ping never answered" >&2; exit 1; }

post() { # path, JSON body, optional bearer token
  curl -fsS --max-time 30 -X POST "$url$1" -H 'Content-Type: application/json' \
    ${3:+-H "Authorization: Bearer $3"} -d "$2"
}

post /api/auth/admin-sign-up \
  "{\"email\":\"$email\",\"name\":\"Admin\",\"password\":\"$password\"}" >/dev/null
token=$(post /api/auth/login "{\"email\":\"$email\",\"password\":\"$password\"}" | jq -er .accessToken)
# only what an export needs, so that the test also proves these five are enough
post /api/api-keys \
  '{"name":"umseitig","permissions":["asset.upload","album.read","album.create","album.update","albumAsset.create"]}' \
  "$token" | jq -er .secret
