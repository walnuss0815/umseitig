#!/usr/bin/env bash
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fail=0

setup_high_vuln() { printf 'requests==2.19.1\n' > requirements.txt; }
setup_medium_vuln() { printf 'requests==2.31.0\n' > requirements.txt; }
setup_ignored_vuln() {
  setup_high_vuln
  printf '# reason: gate test\nCVE-2018-18074\n' > .trivyignore
}
setup_high_misconfig() { printf 'FROM alpine:3.21\nUSER root\nHEALTHCHECK CMD true\n' > Dockerfile; }

scan_vuln() { trivy fs --config "$ROOT/trivy.yaml" --scanners vuln --quiet .; }
scan_config() { trivy config --config "$ROOT/trivy.yaml" --quiet .; }

run_case() {
  local name=$1 want_rc=$2 needle=$3 setup=$4 scan=$5 dir out rc
  dir=$(mktemp -d "$TMP/case.XXXXXX")
  out=$(cd "$dir" && "$setup" && "$scan" 2>&1)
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

run_case "fixable HIGH fails" 1 "CVE-2018-18074" setup_high_vuln scan_vuln
run_case "MEDIUM only passes" 0 "" setup_medium_vuln scan_vuln
run_case ".trivyignore entry passes" 0 "" setup_ignored_vuln scan_vuln
run_case "HIGH misconfiguration fails" 1 "DS-0002" setup_high_misconfig scan_config

exit $fail
