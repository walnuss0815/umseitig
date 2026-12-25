#!/usr/bin/env bash
# Static checks of charts/umseitig, no cluster needed. For every ci/*-values.yaml: helm lint --strict,
# helm template (no Helm hook except the test pod, no External Secrets Operator resources) and
# kubeconform for each version in KUBERNETES_VERSIONS. Then the values schema and README drift,
# the empty-map check of the schema and helm-unittest.
# Needs helm with the plugins unittest and schema (helm plugin install), helm-docs, kubeconform and jq.
set -euo pipefail

: "${KUBERNETES_VERSIONS:?set KUBERNETES_VERSIONS to the Kubernetes versions to check, e.g. \"1.35.0 1.36.0 1.37.0\"}"

root=$(realpath "$(dirname "${BASH_SOURCE[0]}")/..")
chart=$root/charts/umseitig
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# one schema download per URL for all ci files instead of one per render; KUBECONFORM_CACHE keeps them across runs
schemas=${KUBECONFORM_CACHE:-$tmp/schemas}
mkdir -p "$schemas"

fail() { echo "FAIL ${chart#"$root"/}: $*" >&2; exit 1; }

# The schema hosts refuse bursts from shared CI runners now and then. Only a failed download is
# tried again, after a pause; the cache keeps what came through, and a real error fails at once.
validate() {
  local out pause
  for pause in 10 30 60 0; do
    if out=$(kubeconform -strict -summary -cache "$schemas" -kubernetes-version "$1" \
      -schema-location default \
      -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
      "$tmp/rendered.yaml" 2>&1); then
      echo "$out" >&2
      return 0
    fi
    echo "$out" >&2
    grep -q 'failed downloading schema' <<<"$out" && [[ $pause -gt 0 ]] || return 1
    echo "schema download failed, trying again in ${pause}s" >&2
    sleep "$pause"
  done
}

shopt -s nullglob
files=("$chart"/ci/*-values.yaml)
[[ ${#files[@]} -gt 0 ]] || fail "no ci/*-values.yaml"
for f in "${files[@]}"; do
  ci=${f#"$chart"/}
  helm lint --strict "$chart" -f "$f" >&2 || fail "$ci: helm lint"
  helm template ci "$chart" -f "$f" >"$tmp/rendered.yaml" || fail "$ci: helm template"
  if grep 'helm.sh/hook' "$tmp/rendered.yaml" | grep -vqx '[[:space:]]*"helm.sh/hook": test'; then
    fail "$ci: the only Helm hook allowed is the test pod"
  fi
  ! grep -q 'external-secrets.io' "$tmp/rendered.yaml" || fail "$ci: no External Secrets Operator resources"
  for v in $KUBERNETES_VERSIONS; do
    validate "$v" || fail "$ci: kubeconform $v"
  done
done

# helm schema reads .schema.yaml from the working directory
(cd "$root" && helm schema -f charts/umseitig/values.yaml -o "$tmp/values.schema.json") || fail "helm schema"
diff -u "$chart/values.schema.json" "$tmp/values.schema.json" >&2 ||
  fail "values.schema.json is out of date: regenerate it with \`helm schema -f charts/umseitig/values.yaml -o charts/umseitig/values.schema.json\` from the repository root"
jq -e '[paths(objects and .additionalProperties == false and (has("properties") | not))] == []' \
  "$chart/values.schema.json" >/dev/null ||
  fail "values.schema.json closes an empty map: open it with \`# @schema additionalProperties: true; skipProperties\`"

helm unittest "$chart" || fail "helm unittest"

helm-docs --chart-search-root charts --sort-values-order file --sort-sections-order file >&2 || fail "helm-docs"
git -C "$root" diff --exit-code -- charts/umseitig/README.md >&2 ||
  fail "README.md is out of date: regenerate it with helm-docs --chart-search-root charts --sort-values-order file --sort-sections-order file"
docs=$(helm-docs --dry-run --chart-search-root charts --sort-values-order file --sort-sections-order file)
! grep -qE '\|  \|$' <<<"$docs" || fail "a value without a description in the README: add a # -- comment"
! grep -q 'Other Values' <<<"$docs" || fail "a value without a # @section in the README"

echo "ok ${chart#"$root"/}"
