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
  printf 'vulnerabilities:\n  - id: CVE-2018-18074\n    purls:\n      - pkg:pypi/requests@2.19.1\n    statement: gate test\n' > .trivyignore.yaml
}
setup_ignored_other_version() {
  setup_high_vuln
  printf 'vulnerabilities:\n  - id: CVE-2018-18074\n    purls:\n      - pkg:pypi/requests@2.0.0\n    statement: gate test\n' > .trivyignore.yaml
}
setup_high_misconfig() { printf 'FROM alpine:3.21\nUSER root\nHEALTHCHECK CMD true\n' > Dockerfile; }
# Debian 10 is end of life, so its unfixed HIGH findings for adplug stay unfixed
setup_unfixed_high() {
  mkdir -p etc var/lib/dpkg
  printf 'ID=debian\nVERSION_ID="10"\n' > etc/os-release
  printf '10.13\n' > etc/debian_version
  printf 'Package: adplug\nStatus: install ok installed\nArchitecture: amd64\nVersion: 2.3.1-1\nDescription: gate test\n\n' > var/lib/dpkg/status
}

scan_vuln() { trivy fs --config "$ROOT/trivy.yaml" --scanners vuln --quiet .; }
scan_medium() { trivy fs --config "$ROOT/trivy.yaml" --scanners vuln --quiet --severity MEDIUM .; }
scan_config() { trivy config --config "$ROOT/trivy.yaml" --quiet .; }
scan_unfixed() {
  if trivy rootfs --config "$ROOT/trivy.yaml" --scanners vuln --quiet --ignore-unfixed=false .; then
    echo "fixture has no unfixed HIGH finding any more: pick another"
    return 99
  fi
  trivy rootfs --config "$ROOT/trivy.yaml" --scanners vuln --quiet .
}

run_case() {
  local name=$1 want_rc=$2 needle=$3 setup=$4 scan=$5 dir out rc
  dir=$(mktemp -d "$TMP/case.XXXXXX")
  # trivy.yaml names the ignore file, and Trivy fails when it is missing
  out=$(cd "$dir" && : > .trivyignore.yaml && "$setup" && "$scan" 2>&1)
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
run_case "MEDIUM fixture has a MEDIUM finding" 1 "MEDIUM" setup_medium_vuln scan_medium
run_case "MEDIUM only passes" 0 "" setup_medium_vuln scan_vuln
run_case "unfixed HIGH passes" 0 "" setup_unfixed_high scan_unfixed
run_case ".trivyignore.yaml purl entry passes" 0 "" setup_ignored_vuln scan_vuln
run_case ".trivyignore.yaml entry of another version fails" 1 "CVE-2018-18074" setup_ignored_other_version scan_vuln
run_case "HIGH misconfiguration fails" 1 "DS-0002" setup_high_misconfig scan_config

exit $fail
