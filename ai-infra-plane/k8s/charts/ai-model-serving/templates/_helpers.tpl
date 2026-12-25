{{- define "ai-model-serving.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "ai-model-serving.fullname" -}}
{{- printf "%s-%s" .Release.Name (include "ai-model-serving.name" .) | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "ai-model-serving.labels" -}}
app.kubernetes.io/name: {{ include "ai-model-serving.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/part-of: ai-infra-plane
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
environment: {{ .Values.environment | quote }}
{{- end -}}

{{- define "ai-model-serving.selectorLabels" -}}
app.kubernetes.io/name: {{ include "ai-model-serving.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "ai-model-serving.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "ai-model-serving.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}
