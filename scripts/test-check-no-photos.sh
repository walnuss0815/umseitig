#!/usr/bin/env bash
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fail=0

png() {
  printf '\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDAT\x78\x9c\x63\xf8\xff\xbf\x1e\x00\x05\x00\x01\xff\x89\x99\x3d\x1d\x00\x00\x00\x00IEND\xae\x42\x60\x82'
}

setup_none() { :; }
setup_static_png() { mkdir -p frontend/static && png > frontend/static/logo.png; }
setup_fixture_png() { mkdir -p backend/tests/photos/fixtures && png > backend/tests/photos/fixtures/sample.png; }
setup_root_jpg() { printf 'not really a jpeg' > holiday.JPG; }
setup_png_as_txt() { png > notes.txt; }
setup_pdf() { mkdir -p docs && printf '%%PDF-1.4\n' > docs/scan.pdf; }

run_case() {
  local name=$1 want_rc=$2 needle=$3 setup=$4 dir out rc
  dir=$(mktemp -d "$TMP/repo.XXXXXX")
  out=$(cd "$dir" && git init -q -b main && mkdir scripts && cp "$ROOT/scripts/check-no-photos.sh" scripts/ \
    && "$setup" && git add -A && bash scripts/check-no-photos.sh 2>&1)
  rc=$?
  if [ "$rc" -ne "$want_rc" ]; then
    echo "FAIL: $name: exit $rc, want $want_rc"
    echo "$out"
    fail=1
  elif [ -n "$needle" ] && [[ "$out" != *"$needle"* ]]; then
    echo "FAIL: $name: output does not contain '$needle'"
    echo "$out"
    fail=1
  else
    echo "ok: $name"
  fi
}

run_case "empty repo passes" 0 "" setup_none
run_case "png under frontend/static passes" 0 "" setup_static_png
run_case "png under backend fixtures passes" 0 "" setup_fixture_png
run_case "uppercase JPG at root fails" 1 "holiday.JPG" setup_root_jpg
run_case "png content in .txt fails" 1 "notes.txt" setup_png_as_txt
run_case "pdf under docs fails" 1 "docs/scan.pdf" setup_pdf

nofile_bin="$TMP/nofile-bin"
nofile_repo="$TMP/nofile-repo"
mkdir -p "$nofile_bin" "$nofile_repo/scripts"
for tool in bash git; do ln -s "$(command -v "$tool")" "$nofile_bin/$tool"; done
cp "$ROOT/scripts/check-no-photos.sh" "$nofile_repo/scripts/"
(cd "$nofile_repo" && git init -q -b main && png > notes.txt && git add -A)
out=$(cd "$nofile_repo" && PATH="$nofile_bin" bash scripts/check-no-photos.sh 2>&1)
rc=$?
if [ "$rc" -ne 2 ]; then
  echo "FAIL: missing file(1) exits 2: exit $rc, want 2"
  echo "$out"
  fail=1
else
  echo "ok: missing file(1) exits 2"
fi

exit $fail
