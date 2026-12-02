# deploy/windows/instalar_tunel.ps1
#
# Publishes the MCP server over HTTPS with a Cloudflare Tunnel (free plan, no
# open ports, Apache untouched). Needs the domain active in Cloudflare.
# ADMINISTRATOR PowerShell:
#
#   powershell -ExecutionPolicy Bypass -File .\deploy\windows\instalar_tunel.ps1 -Hostname mcp.rodiva.mx
#
# Creates tunnel "odoo-mcp", the DNS record, C:\cloudflared\config.yml and the
# startup task "CloudflareTunnelOdooMCP" (log C:\cloudflared\logs\tunel.log).
# Production already has it (December 2026); kept here to rebuild it.
#
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 files as ANSI.

param(
    [Parameter(Mandatory = $true)][string]$Hostname,
    [string]$Tunel = "odoo-mcp",
    [int]$Puerto = 8050,
    [string]$Carpeta = "C:\cloudflared"
)
$ErrorActionPreference = "Continue"   # cloudflared logs to stderr

if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
    winget install -e --id Cloudflare.cloudflared --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
$Exe = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $Exe) {
    $Exe = (Get-ChildItem "C:\Program Files*\cloudflared", "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse `
        -Filter cloudflared.exe -ErrorAction SilentlyContinue | Select-Object -First 1).FullName
}
if (-not $Exe) { throw "cloudflared not found; open a new PowerShell and run this again" }
New-Item -ItemType Directory -Force $Carpeta, "$Carpeta\logs" | Out-Null
Copy-Item -Force $Exe "$Carpeta\cloudflared.exe"
$Cf = "$Carpeta\cloudflared.exe"

if (-not (Test-Path "$env:USERPROFILE\.cloudflared\cert.pem")) { & $Cf tunnel login }
$Lista = & $Cf tunnel list --output json 2>$null | ConvertFrom-Json
$T = $Lista | Where-Object { $_.name -eq $Tunel } | Select-Object -First 1
if (-not $T) {
    & $Cf tunnel create $Tunel
    $T = (& $Cf tunnel list --output json 2>$null | ConvertFrom-Json) | Where-Object { $_.name -eq $Tunel } | Select-Object -First 1
}
if (-not $T) { throw "Could not create the tunnel" }
$Id = $T.id
Copy-Item -Force "$env:USERPROFILE\.cloudflared\$Id.json" "$Carpeta\$Id.json"
& $Cf tunnel route dns $Tunel $Hostname

@(
    "tunnel: $Id",
    "credentials-file: $Carpeta\$Id.json",
    "ingress:",
    "  - hostname: $Hostname",
    "    service: http://127.0.0.1:$Puerto",
    "  - service: http_status:404"
) | Set-Content -Encoding ASCII "$Carpeta\config.yml"
icacls "$Carpeta\$Id.json" /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" | Out-Null

$A = New-ScheduledTaskAction -Execute "cmd.exe" `
    -Argument "/c $Cf --no-autoupdate --config $Carpeta\config.yml tunnel run $Tunel >> $Carpeta\logs\tunel.log 2>&1"
$S = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "CloudflareTunnelOdooMCP" -Action $A -Trigger (New-ScheduledTaskTrigger -AtStartup) `
    -Settings $S -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName "CloudflareTunnelOdooMCP"
Start-Sleep -Seconds 15
try { $H = Invoke-RestMethod "https://$Hostname/healthz"; Write-Host "https://$Hostname OK (version $($H.version))" -ForegroundColor Green }
catch { Write-Host "Not answering yet; see $Carpeta\logs\tunel.log" -ForegroundColor Yellow }
