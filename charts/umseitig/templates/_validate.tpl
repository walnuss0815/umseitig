{{/*
Fail the render on invalid or incomplete values. Included once by server-deployment.yaml.
*/}}
{{- define "umseitig.validateValues" -}}
{{- $pg := .Values.postgres -}}

{{- range $name, $entry := dict "secretKey" .Values.secretKey "metricsToken" .Values.metricsToken "oidc.clientId" .Values.oidc.clientId "oidc.clientSecret" .Values.oidc.clientSecret "postgres.username" .Values.postgres.username "postgres.password" .Values.postgres.password "models.apiKey" .Values.models.apiKey -}}
{{- $ref := ($entry | default dict).secretKeyRef | default dict -}}
{{- if and $ref.name (not $ref.key) -}}
{{- fail (printf "%s.secretKeyRef.key is required when %s.secretKeyRef.name is set" $name $name) -}}
{{- end -}}
{{- if and $ref.key (not $ref.name) -}}
{{- fail (printf "%s.secretKeyRef.name is required when %s.secretKeyRef.key is set" $name $name) -}}
{{- end -}}
{{- end -}}

{{- if not (include "umseitig.secretConfigured" .Values.secretKey) -}}
{{- fail "secretKey is required: set secretKey.value (e.g. the output of openssl rand -base64 48) or secretKey.secretKeyRef.name and .key" -}}
{{- end -}}
{{- if not $pg.host -}}
{{- fail "postgres.host is required, e.g. postgres.host=umseitig-db-rw for the read-write Service of a CloudNativePG cluster" -}}
{{- end -}}
{{- if not (include "umseitig.secretConfigured" $pg.username) -}}
{{- fail "postgres.username is required: set postgres.username.value or postgres.username.secretKeyRef.name and .key" -}}
{{- end -}}
{{- if not (include "umseitig.secretConfigured" $pg.password) -}}
{{- fail "postgres.password is required: set postgres.password.value or postgres.password.secretKeyRef.name and .key" -}}
{{- end -}}
{{- if and (not ($pg.username.secretKeyRef | default dict).name) (regexMatch "[@:/?#%\\[\\] ]" (toString $pg.username.value)) -}}
{{- fail "postgres.username.value must be URL-safe: it is inserted into UMSEITIG_DATABASE_URL unencoded; avoid @ : / ? # % [ ] and spaces" -}}
{{- end -}}
{{- if and (not ($pg.password.secretKeyRef | default dict).name) (regexMatch "[@:/?#%\\[\\] ]" (toString $pg.password.value)) -}}
{{- fail "postgres.password.value must be URL-safe: it is inserted into UMSEITIG_DATABASE_URL unencoded; avoid @ : / ? # % [ ] and spaces" -}}
{{- end -}}
{{- if and (has (include "umseitig.databaseSslMode" .) (list "verify-ca" "verify-full")) (not (include "umseitig.databaseCaSecretName" .)) -}}
{{- fail "postgres.caSecretKeyRef.name is required for postgres.sslMode verify-ca and verify-full: the driver does not read the system CAs" -}}
{{- end -}}
{{- if and (or (gt (int .Values.server.replicaCount) 1) .Values.server.autoscaling.enabled) (not (has "ReadWriteMany" .Values.persistence.data.accessModes)) (not .Values.persistence.data.existingClaim) -}}
{{- fail "server.replicaCount above 1 and server.autoscaling need persistence.data.accessModes with ReadWriteMany, or persistence.data.existingClaim" -}}
{{- end -}}
{{- if and .Values.server.autoscaling.enabled (not .Values.server.autoscaling.targetCPUUtilizationPercentage) (not .Values.server.autoscaling.targetMemoryUtilizationPercentage) -}}
{{- fail "server.autoscaling requires targetCPUUtilizationPercentage or targetMemoryUtilizationPercentage" -}}
{{- end -}}
{{- if and .Values.server.podDisruptionBudget.enabled (not (include "umseitig.isSet" .Values.server.podDisruptionBudget.minAvailable)) (not (include "umseitig.isSet" .Values.server.podDisruptionBudget.maxUnavailable)) -}}
{{- fail "server.podDisruptionBudget requires minAvailable or maxUnavailable" -}}
{{- end -}}
{{- if and .Values.serviceMonitor.enabled (not (include "umseitig.secretConfigured" .Values.metricsToken)) -}}
{{- fail "serviceMonitor.enabled requires metricsToken: set metricsToken.value or metricsToken.secretKeyRef.name and .key" -}}
{{- end -}}
{{- end }}
