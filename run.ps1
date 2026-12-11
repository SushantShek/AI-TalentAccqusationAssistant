# Start / stop the full stack on Podman from Windows behind the corporate proxy.
#   .\run.ps1          # up (build if needed)
#   .\run.ps1 down     # stop and remove containers (volumes kept)
#   .\run.ps1 status   # container list + URL checks
#
# Why this exists: docker-compose.exe hangs over ssh://, so we tunnel the Podman VM socket to
# tcp://127.0.0.1:2375, and the Docker Desktop credential helper in ~/.docker/config.json is
# missing, so we use a clean DOCKER_CONFIG. The VM needs the proxy root CA and the Alpine
# mirror mount configured once (see README notes / containers.conf in the VM).
param([ValidateSet("up","down","status")][string]$Action = "up")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$port    = 2375
$compose = (Get-Command docker-compose.exe -ErrorAction SilentlyContinue).Source
if (-not $compose) { throw "docker-compose.exe not found on PATH" }

# 1. Podman VM running?
$machine = podman machine inspect | ConvertFrom-Json
if ($machine[0].State -ne "running") { podman machine start }
$machine = podman machine inspect | ConvertFrom-Json
$sshPort = $machine[0].SSHConfig.Port
$key     = $machine[0].SSHConfig.IdentityPath

# 2. Tunnel VM socket -> localhost:2375 (skip if already answering)
function Test-Tunnel { try { (Invoke-WebRequest "http://127.0.0.1:$port/_ping" -UseBasicParsing -TimeoutSec 3).Content -eq "OK" } catch { $false } }
if (-not (Test-Tunnel)) {
    Start-Process ssh -WindowStyle Hidden -ArgumentList @(
        "-i", "`"$key`"", "-p", "$sshPort", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=NUL",
        "-o", "ExitOnForwardFailure=yes", "-N",
        "-L", "127.0.0.1:${port}:/run/user/1000/podman/podman.sock", "user@127.0.0.1")
    1..15 | ForEach-Object { if (Test-Tunnel) { return } ; Start-Sleep 1 }
    if (-not (Test-Tunnel)) { throw "Could not reach the Podman socket through the ssh tunnel" }
}

# 3. Environment for compose
$env:DOCKER_HOST   = "tcp://127.0.0.1:$port"
$cfg = Join-Path $env:TEMP "interview-agent-dockercfg"
New-Item -ItemType Directory -Force $cfg | Out-Null
Set-Content (Join-Path $cfg "config.json") '{"auths":{}}' -Encoding ascii
$env:DOCKER_CONFIG = $cfg

$c = @("--progress", "plain", "--profile", "app")   # docker-compose.override.yml is auto-loaded

switch ($Action) {
    "down"   { & $compose @c down }
    "up"     {
        & $compose @c up -d --build
        if ($LASTEXITCODE -ne 0) {
            # minio-init can race MinIO's startup; a second pass fixes it.
            Write-Host "First pass failed, retrying once..."
            Start-Sleep 5
            & $compose @c up -d
        }
    }
}

if ($Action -ne "down") {
    podman machine ssh "podman ps -a --format '{{.Names}}  {{.Status}}'"
    foreach ($u in "http://localhost:8000/healthz","http://localhost:3000","http://localhost:3001","http://localhost:8080/realms/interview") {
        $code = try { (Invoke-WebRequest $u -UseBasicParsing -TimeoutSec 20).StatusCode } catch { $_.Exception.Response.StatusCode.value__ }
        "{0,-45} {1}" -f $u, $code
    }
}
