{{- define "llminion.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "llminion.labels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "llminion.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "llminion.apiKeySecret" -}}
{{- if .Values.llmApiKey.existingSecret -}}
{{- .Values.llmApiKey.existingSecret -}}
{{- else -}}
{{- include "llminion.fullname" . -}}
{{- end -}}
{{- end -}}

{{- define "llminion.llamacppName" -}}
{{- printf "%s-llamacpp" (include "llminion.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
The server configuration. With llamacpp.enabled, llm.base_url and llm.model
point at the in-cluster model server; every other setting comes from `config`.
*/}}
{{- define "llminion.config" -}}
{{- $cfg := deepCopy .Values.config -}}
{{- if .Values.llamacpp.enabled -}}
{{- $llm := default (dict) $cfg.llm -}}
{{- $_ := set $llm "base_url" (printf "http://%s:%v/v1" (include "llminion.llamacppName" .) .Values.llamacpp.port) -}}
{{- $_ := set $llm "model" .Values.llamacpp.model -}}
{{- $_ := set $cfg "llm" $llm -}}
{{- end -}}
{{- if or .Values.redis.enabled .Values.redis.external.host -}}
{{- $state := default (dict) $cfg.state -}}
{{- $redis := default (dict) $state.redis -}}
{{- if .Values.redis.enabled -}}
{{- $_ := set $redis "host" (include "llminion.redisName" .) -}}
{{- $_ := set $redis "port" 6379 -}}
{{- else -}}
{{- $_ := set $redis "host" .Values.redis.external.host -}}
{{- $_ := set $redis "port" .Values.redis.external.port -}}
{{- end -}}
{{- $_ := set $state "redis" $redis -}}
{{- $_ := set $cfg "state" $state -}}
{{- end -}}
{{- toYaml $cfg -}}
{{- end -}}

{{- define "llminion.redisName" -}}
{{- printf "%s-redis" (include "llminion.fullname" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}
