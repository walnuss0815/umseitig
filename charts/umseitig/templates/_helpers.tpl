{{- define "umseitig.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 50 | trimSuffix "-" -}}
{{- else if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "umseitig.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}

{{- define "umseitig.selector" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "umseitig.image" -}}
{{ .Values.image.repository }}{{ if .Values.image.digest }}@{{ .Values.image.digest }}{{ else }}:{{ .Values.image.tag | default .Chart.AppVersion }}{{ end }}
{{- end -}}

{{- /* The edge tag moves, so it is pulled on every start unless a digest pins it. */ -}}
{{- define "umseitig.pullPolicy" -}}
{{- if .Values.image.pullPolicy -}}
{{ .Values.image.pullPolicy }}
{{- else if and (not .Values.image.digest) (eq (.Values.image.tag | default .Chart.AppVersion) "edge") -}}
Always
{{- else -}}
IfNotPresent
{{- end -}}
{{- end -}}

{{- define "umseitig.modelsImage" -}}
{{- $v := .Values.models.variant -}}
{{ .Values.models.image.repository }}:server{{ if ne $v "cpu" }}-{{ $v }}{{ end }}-{{ .Values.models.image.release }}
{{- end -}}

{{- define "umseitig.secretName" -}}
{{ .Values.secret.existingSecret | default (include "umseitig.fullname" .) }}
{{- end -}}

{{- define "umseitig.dataClaim" -}}
{{ .Values.persistence.existingClaim | default (printf "%s-data" (include "umseitig.fullname" .)) }}
{{- end -}}

{{- define "umseitig.secretRef" -}}
valueFrom:
  secretKeyRef:
    name: {{ include "umseitig.secretName" .root }}
    key: {{ .key }}
{{- if .optional }}
    optional: true
{{- end }}
{{- end -}}

{{- /* Environment shared by app, worker and the migrate job. */ -}}
{{- define "umseitig.env" -}}
- name: UMSEITIG_SECRET_KEY
  {{- include "umseitig.secretRef" (dict "root" . "key" "secret-key") | nindent 2 }}
- name: UMSEITIG_DATABASE_URL
  {{- include "umseitig.secretRef" (dict "root" . "key" "database-url") | nindent 2 }}
- name: UMSEITIG_OIDC_CLIENT_SECRET
  {{- include "umseitig.secretRef" (dict "root" . "key" "oidc-client-secret" "optional" true) | nindent 2 }}
- name: UMSEITIG_METRICS_TOKEN
  {{- include "umseitig.secretRef" (dict "root" . "key" "metrics-token" "optional" true) | nindent 2 }}
- name: TZ
  value: {{ .Values.timezone | quote }}
- name: ORT_DISABLE_TELEMETRY
  value: "1"
{{- with .Values.baseUrl }}
- name: UMSEITIG_BASE_URL
  value: {{ . | quote }}
{{- end }}
{{- with .Values.trustedProxies }}
- name: UMSEITIG_TRUSTED_PROXIES
  value: {{ . | quote }}
{{- end }}
{{- range $name, $value := .Values.oidc }}
{{- if $value }}
- name: UMSEITIG_OIDC_{{ $name | snakecase | upper }}
  value: {{ $value | quote }}
{{- end }}
{{- end }}
{{- if .Values.models.enabled }}
- name: UMSEITIG_MODEL_URL
  value: {{ printf "http://%s-models:%d/v1" (include "umseitig.fullname" .) (int .Values.models.service.port) | quote }}
- name: UMSEITIG_MODEL_NAME
  value: {{ .Values.models.alias | quote }}
{{- end }}
{{- with .Values.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{- define "umseitig.dataVolumes" -}}
- name: data
  persistentVolumeClaim:
    claimName: {{ include "umseitig.dataClaim" . }}
{{- range $name := list "import" "export" }}
{{- $cfg := index $.Values $name }}
- name: {{ $name }}
  {{- if $cfg.existingClaim }}
  persistentVolumeClaim:
    claimName: {{ $cfg.existingClaim }}
  {{- else if $cfg.hostPath }}
  hostPath:
    path: {{ $cfg.hostPath }}
    type: Directory
  {{- else }}
  emptyDir: {}
  {{- end }}
{{- end }}
- name: tmp
  emptyDir: {}
{{- end -}}

{{- define "umseitig.dataMounts" -}}
- name: data
  mountPath: /data
- name: import
  mountPath: /import
- name: export
  mountPath: /export
- name: tmp
  mountPath: /tmp
{{- end -}}
