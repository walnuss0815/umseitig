{{/*
Expand the name of the chart.
*/}}
{{- define "umseitig.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
It is cut at 50 characters so that suffixes such as "-models" stay valid DNS labels.
If release name contains chart name it will be used as a full name.
*/}}
{{- define "umseitig.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 50 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 50 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 50 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "umseitig.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "umseitig.labels" -}}
helm.sh/chart: {{ include "umseitig.chart" . }}
{{ include "umseitig.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "umseitig.selectorLabels" -}}
app.kubernetes.io/name: {{ include "umseitig.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Selector labels scoped to a workload component (server, worker, models).
Usage: include "umseitig.componentSelectorLabels" (dict "root" $ "component" "server")
*/}}
{{- define "umseitig.componentSelectorLabels" -}}
{{ include "umseitig.selectorLabels" .root }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "umseitig.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "umseitig.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/*
Container image of the server and the worker: repository@digest if a digest is
set, else repository:tag with the chart's appVersion as the default tag.
*/}}
{{- define "umseitig.image" -}}
{{- if .Values.image.digest -}}
{{- printf "%s@%s" .Values.image.repository .Values.image.digest -}}
{{- else -}}
{{- printf "%s:%s" .Values.image.repository (.Values.image.tag | default .Chart.AppVersion | toString) -}}
{{- end -}}
{{- end }}

{{/*
Image pull policy of the server and the worker. The edge tag moves, so it is
pulled on every start unless a digest pins it.
*/}}
{{- define "umseitig.pullPolicy" -}}
{{- if .Values.image.pullPolicy -}}
{{- .Values.image.pullPolicy -}}
{{- else if and (not .Values.image.digest) (eq (.Values.image.tag | default .Chart.AppVersion | toString) "edge") -}}
Always
{{- else -}}
IfNotPresent
{{- end -}}
{{- end }}

{{/*
Container env entries from a map of name to value. A map value is a
Kubernetes valueFrom object, anything else is rendered with tpl.
Usage: include "umseitig.env" (dict "env" .Values.server.env "root" $)
*/}}
{{- define "umseitig.env" -}}
{{- range $name, $value := .env }}
- name: {{ $name | quote }}
  {{- if kindIs "map" $value }}
  valueFrom:
    {{- toYaml $value | nindent 4 }}
  {{- else }}
  value: {{ tpl (toString $value) $.root | quote }}
  {{- end }}
{{- end }}
{{- end }}

{{/*
Returns "true" when a value is set, i.e. neither null nor an empty string.
Unlike a plain truthiness check, `0` counts as set.
*/}}
{{- define "umseitig.isSet" -}}
{{- if not (or (kindIs "invalid" .) (eq (toString .) "")) -}}true{{- end -}}
{{- end }}

{{/*
`emptyDir` volume source with an optional size limit.
Usage: include "umseitig.emptyDir" .Values.server.tmpSizeLimit
*/}}
{{- define "umseitig.emptyDir" -}}
{{- if . -}}
emptyDir:
  sizeLimit: {{ . }}
{{- else -}}
emptyDir: {}
{{- end -}}
{{- end }}

{{/*
"true" if a {value, secretKeyRef: {name, key}} object is set in any way.
Usage: include "umseitig.secretConfigured" .Values.x
*/}}
{{- define "umseitig.secretConfigured" -}}
{{- if or .value (.secretKeyRef | default dict).name }}true{{ end }}
{{- end }}

{{/*
valueFrom.secretKeyRef for a {value, secretKeyRef: {name, key}} object:
the user's Secret, else the chart-managed Secret "managedName".
"key" is the key of the value in the chart-managed Secret.
Usage: include "umseitig.secretKeyRef" (dict "root" $ "secret" .Values.x "path" "x" "key" "x" "managedName" (include "umseitig.appSecretName" $))
*/}}
{{- define "umseitig.secretKeyRef" -}}
{{- $ref := .secret.secretKeyRef | default dict -}}
secretKeyRef:
  {{- if $ref.name }}
  name: {{ tpl (toString $ref.name) .root | quote }}
  key: {{ tpl (toString (required (printf "%s.secretKeyRef.key is required when %s.secretKeyRef.name is set" .path .path) $ref.key)) .root | quote }}
  {{- else }}
  name: {{ .managedName }}
  key: {{ .key | quote }}
  {{- end }}
{{- end }}

{{/*
Name of the chart-managed Secret with `secretKey` and `metricsToken`.
*/}}
{{- define "umseitig.appSecretName" -}}
{{- include "umseitig.fullname" . }}
{{- end }}

{{/*
Name of the chart-managed Secret with the SSO client ID and secret.
*/}}
{{- define "umseitig.oidcSecretName" -}}
{{- include "umseitig.fullname" . }}-oidc
{{- end }}

{{/*
Name of the chart-managed Secret with the model server `api-key`.
*/}}
{{- define "umseitig.modelsSecretName" -}}
{{- include "umseitig.fullname" . }}-models
{{- end }}

{{/*
Name of the Service of the model server.
*/}}
{{- define "umseitig.modelsServiceName" -}}
{{- include "umseitig.fullname" . }}-models
{{- end }}

{{/*
Name of the chart-managed Secret with the database `username` and `password`.
*/}}
{{- define "umseitig.databaseCredentialName" -}}
{{- include "umseitig.fullname" . }}-postgresql-credentials
{{- end }}

{{/*
Claim name of a persistence entry; empty when it falls back to an emptyDir.
Usage: include "umseitig.claimName" (dict "root" $ "name" "data")
*/}}
{{- define "umseitig.claimName" -}}
{{- $p := index .root.Values.persistence .name -}}
{{- if $p.existingClaim -}}
{{ tpl (toString $p.existingClaim) .root }}
{{- else if $p.enabled -}}
{{ include "umseitig.fullname" .root }}-{{ .name }}
{{- end -}}
{{- end }}

{{/*
Pod volume source of a persistence entry. A shared volume fails instead of
falling back to an emptyDir.
Usage: include "umseitig.volumeSource" (dict "root" $ "name" "data" "shared" true)
*/}}
{{- define "umseitig.volumeSource" -}}
{{- $p := index .root.Values.persistence .name -}}
{{- $claim := include "umseitig.claimName" . -}}
{{- if $claim -}}
persistentVolumeClaim:
  claimName: {{ $claim | quote }}
{{- else if .shared -}}
{{- fail (printf "persistence.%s needs enabled: true or existingClaim: the volume is shared by several pods" .name) -}}
{{- else -}}
emptyDir: {{ ternary (dict "sizeLimit" $p.sizeLimit) (dict) (not (empty $p.sizeLimit)) | toJson }}
{{- end -}}
{{- end }}

{{/*
valueFrom block of the database username (`DB_USERNAME`).
*/}}
{{- define "umseitig.databaseUsernameEnv" -}}
valueFrom:
  {{- include "umseitig.secretKeyRef" (dict "root" . "secret" .Values.postgres.username "path" "postgres.username" "key" "username" "managedName" (include "umseitig.databaseCredentialName" .)) | nindent 2 }}
{{- end }}

{{/*
valueFrom block of the database password (`DB_PASSWORD`).
*/}}
{{- define "umseitig.databasePasswordEnv" -}}
valueFrom:
  {{- include "umseitig.secretKeyRef" (dict "root" . "secret" .Values.postgres.password "path" "postgres.password" "key" "password" "managedName" (include "umseitig.databaseCredentialName" .)) | nindent 2 }}
{{- end }}

{{/*
Effective libpq sslmode of the database connection. Empty requires TLS.
*/}}
{{- define "umseitig.databaseSslMode" -}}
{{- .Values.postgres.sslMode | default "require" -}}
{{- end }}

{{/*
Secret name and key of the database CA certificate.
*/}}
{{- define "umseitig.databaseCaSecretName" -}}
{{- if .Values.postgres.caSecretKeyRef.name -}}
{{- tpl (toString .Values.postgres.caSecretKeyRef.name) . -}}
{{- end -}}
{{- end }}

{{- define "umseitig.databaseCaSecretKey" -}}
{{- .Values.postgres.caSecretKeyRef.key | default "ca.crt" -}}
{{- end }}

{{/*
Returns "true" when the CA certificate is mounted into the pods.
*/}}
{{- define "umseitig.databaseCaMounted" -}}
{{- if and (has (include "umseitig.databaseSslMode" .) (list "verify-ca" "verify-full")) (include "umseitig.databaseCaSecretName" .) -}}true{{- end -}}
{{- end }}

{{/*
UMSEITIG_DATABASE_URL. Kubernetes expands $(DB_USERNAME) and $(DB_PASSWORD) in
a plain value, so the credentials stay in their Secrets. libpq 16 or newer
reads the system CAs with sslrootcert=system.
*/}}
{{- define "umseitig.databaseUrl" -}}
{{- $mode := include "umseitig.databaseSslMode" . -}}
{{- $pg := .Values.postgres -}}
{{- printf "postgresql+psycopg://$(DB_USERNAME):$(DB_PASSWORD)@%s:%s/%s?sslmode=%s" (toString $pg.host) (toString $pg.port) (toString $pg.database) $mode -}}
{{- if include "umseitig.databaseCaMounted" . -}}
&sslrootcert=/etc/umseitig/db-ca/ca.crt
{{- else if has $mode (list "verify-ca" "verify-full") -}}
&sslrootcert=system
{{- end -}}
{{- end }}
