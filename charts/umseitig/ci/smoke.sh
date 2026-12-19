#!/usr/bin/env bash
# Smoke test against a release in the current cluster.
#   IMAGE=<image> smoke.sh seed   [service]  creates the admin, uploads a generated JPEG, records it
#   smoke.sh verify [service]                logs in again and checks that the photo and its file are still there
# State lives in $STATE_DIR (default: a temp dir that is kept between the two calls via the env var).
set -euo pipefail

mode=${1:?usage: smoke.sh seed|verify [service]}
service=${2:-umseitig}
state=${STATE_DIR:?set STATE_DIR to a directory that survives between seed and verify}
port=${LOCAL_PORT:-18080}
url=http://127.0.0.1:$port
jar=$state/cookies
user=ci-admin
password=ci-admin-password-1234

mkdir -p "$state"
kubectl port-forward "svc/$service" "$port:8080" >"$state/port-forward.log" 2>&1 &
forward=$!
trap 'kill "$forward" 2>/dev/null || true' EXIT

for _ in $(seq 60); do
  curl -sf "$url/health/ready" >/dev/null && break
  sleep 1
done
curl -sf "$url/health/ready" >/dev/null || { echo "app not ready" >&2; cat "$state/port-forward.log" >&2; exit 1; }

# prints a Python expression of the JSON on stdin, e.g. json 'd["needed"]'
json() { python3 -c 'import json, sys; d = json.load(sys.stdin); print('"$1"')'; }
api() { curl -sS --fail-with-body -H "X-Umseitig: 1" -b "$jar" -c "$jar" -H 'Content-Type: application/json' "$@"; }

case $mode in
  seed)
    : "${IMAGE:?set IMAGE to an image that contains Pillow}"
    docker run --rm "$IMAGE" python -c '
import random, sys
from PIL import Image, ImageDraw
random.seed(1)
im = Image.new("RGB", (1200, 800), (235, 225, 205))
d = ImageDraw.Draw(im)
for _ in range(60):
    x, y = random.randrange(1000), random.randrange(600)
    d.ellipse([x, y, x + random.randrange(40, 200), y + random.randrange(40, 200)],
              fill=tuple(random.randrange(256) for _ in range(3)))
im.save(sys.stdout.buffer, "JPEG", quality=90)
' >"$state/photo.jpg"
    [ "$(api "$url/api/v1/setup" | json 'd["needed"]')" = True ]
    api -X POST "$url/api/v1/setup" \
      -d "{\"username\":\"$user\",\"display_name\":\"CI Admin\",\"password\":\"$password\",\"language\":\"en\"}" >/dev/null
    curl -sS --fail-with-body -b "$jar" -c "$jar" -H "X-Umseitig: 1" -F 'files[]=@'"$state/photo.jpg"';type=image/jpeg' \
      -F pairing_mode=fronts_only "$url/api/v1/uploads" >"$state/upload.json"
    ;;
  verify)
    api -X POST "$url/api/v1/auth/login" -d "{\"username\":\"$user\",\"password\":\"$password\"}" >/dev/null
    ;;
  *) echo "unknown mode $mode" >&2; exit 2 ;;
esac

# the photo is listed once the import has run; the worker may take a moment
for _ in $(seq 60); do
  api "$url/api/v1/photos" >"$state/photos.json"
  [ "$(json 'len(d["items"])' <"$state/photos.json")" -ge 1 ] && break
  sleep 1
done
id=$(json 'd["items"][0]["id"]' <"$state/photos.json")

# the worker renders the full-size file, which proves it shares /data with the app
download_sha() {
  for _ in $(seq 90); do
    if curl -sf -b "$jar" "$url/api/v1/photos/$id/download" -o "$state/download.jpg"; then
      sha256sum <"$state/download.jpg"
      return
    fi
    sleep 1
  done
  echo "download of $id failed" >&2
  return 1
}

if [ "$mode" = seed ]; then
  echo "$id" >"$state/photo-id"
  download_sha >"$state/photo-sha"
else
  [ "$id" = "$(cat "$state/photo-id")" ] || { echo "photo id changed" >&2; exit 1; }
  [ "$(download_sha)" = "$(cat "$state/photo-sha")" ] || { echo "photo file changed" >&2; exit 1; }
fi
echo "$mode ok: photo $id"
