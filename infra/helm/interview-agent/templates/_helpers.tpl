{{/*
Common helpers for the interview-agent chart.
*/}}

{{- define "interview-agent.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "interview-agent.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "interview-agent.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
app.kubernetes.io/name: {{ include "interview-agent.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: interview-agent
interview-agent/environment: {{ .Values.global.environment | quote }}
interview-agent/region: {{ .Values.global.region | quote }}
{{- end -}}

{{/* Selector labels for a component. Usage: include "interview-agent.selectorLabels" (dict "root" $ "component" "api") */}}
{{- define "interview-agent.selectorLabels" -}}
app.kubernetes.io/name: {{ include "interview-agent.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/* Component resource name: <fullname>-<component> */}}
{{- define "interview-agent.componentName" -}}
{{- printf "%s-%s" (include "interview-agent.fullname" .root) .component | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/* First-party image reference. Usage: include "interview-agent.image" (dict "root" $ "image" .Values.api.image) */}}
{{- define "interview-agent.image" -}}
{{- $tag := .image.tag | default .root.Values.image.tag | default .root.Chart.AppVersion -}}
{{- printf "%s/%s:%s" .root.Values.image.registry .image.repository $tag -}}
{{- end -}}

{{/* Name of the Secret holding runtime secrets. */}}
{{- define "interview-agent.secretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{- .Values.secrets.existingSecret -}}
{{- else -}}
{{- printf "%s-secrets" (include "interview-agent.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/* Effective Cerbos URL seen by the API. */}}
{{- define "interview-agent.cerbosUrl" -}}
{{- if .Values.config.CERBOS_URL -}}
{{- .Values.config.CERBOS_URL -}}
{{- else if eq .Values.cerbos.mode "sidecar" -}}
{{- printf "http://localhost:%d" (int .Values.cerbos.httpPort) -}}
{{- else -}}
{{- printf "http://%s:%d" (include "interview-agent.componentName" (dict "root" . "component" "cerbos")) (int .Values.cerbos.httpPort) -}}
{{- end -}}
{{- end -}}

{{/* Hostnames */}}
{{- define "interview-agent.host.api" -}}{{ .Values.ingress.hosts.api | default (printf "api.%s" .Values.global.domain) }}{{- end -}}
{{- define "interview-agent.host.console" -}}{{ .Values.ingress.hosts.console | default .Values.console.host | default (printf "console.%s" .Values.global.domain) }}{{- end -}}
{{- define "interview-agent.host.candidate" -}}{{ .Values.ingress.hosts.candidate | default .Values.candidate.host | default (printf "candidate.%s" .Values.global.domain) }}{{- end -}}

{{/* envFrom shared by every backend container */}}
{{- define "interview-agent.backendEnvFrom" -}}
- configMapRef:
    name: {{ include "interview-agent.fullname" . }}-config
- secretRef:
    name: {{ include "interview-agent.secretName" . }}
{{- end -}}

{{/* Writable scratch volumes needed with readOnlyRootFilesystem */}}
{{- define "interview-agent.tmpVolumes" -}}
- name: tmp
  emptyDir: {}
{{- end -}}
{{- define "interview-agent.tmpVolumeMounts" -}}
- name: tmp
  mountPath: /tmp
{{- end -}}

{{/*
Cerbos container (used by the Deployment and as an api sidecar).
Usage: include "interview-agent.cerbosContainer" $
*/}}
{{- define "interview-agent.cerbosContainer" -}}
- name: cerbos
  image: {{ printf "%s/%s:%s" .Values.cerbos.image.registry .Values.cerbos.image.repository .Values.cerbos.image.tag }}
  imagePullPolicy: {{ .Values.image.pullPolicy }}
  args: ["server", "--config=/config/.cerbos.yaml"]
  ports:
    - name: http
      containerPort: {{ .Values.cerbos.httpPort }}
    - name: grpc
      containerPort: {{ .Values.cerbos.grpcPort }}
  {{- if .Values.cerbos.storage.git.existingSecret }}
  env:
    - name: CERBOS_GIT_TOKEN
      valueFrom:
        secretKeyRef:
          name: {{ .Values.cerbos.storage.git.existingSecret }}
          key: token
          optional: true
  {{- end }}
  livenessProbe:
    httpGet:
      path: /_cerbos/health
      port: http
    initialDelaySeconds: 5
  readinessProbe:
    httpGet:
      path: /_cerbos/health
      port: http
  resources:
    {{- toYaml .Values.cerbos.resources | nindent 4 }}
  securityContext:
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: [ALL]
  volumeMounts:
    - name: cerbos-config
      mountPath: /config
      readOnly: true
    - name: cerbos-work
      mountPath: /work
{{- end -}}

{{- define "interview-agent.cerbosVolumes" -}}
- name: cerbos-config
  configMap:
    name: {{ include "interview-agent.fullname" . }}-cerbos-config
- name: cerbos-work
  emptyDir: {}
{{- end -}}
