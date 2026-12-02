# deploy/windows/reiniciar.ps1
#
# Restarts the MCP server (and the Cloudflare tunnel with -Tunel) and checks
# that it answers. Exit code 0 when /healthz answers, 1 otherwise.
# Used by actualizar_diario.ps1; also handy by hand (administrator PowerShell):
#
#   powershell -ExecutionPolicy Bypass -File .\deploy\windows\reiniciar.ps1
#   powershell -ExecutionPolicy Bypass -File .\deploy\windows\reiniciar.ps1 -Tunel
#
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 files as ANSI.

param([switch]$Tunel, [int]$Puerto = 0, [int]$Espera = 40)

$ProjectDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Puerto) {
    $Puerto = 8050
    $EnvFile = Join-Path $ProjectDir ".env"
    if (Test-Path $EnvFile) {
        $Linea = Get-Content $EnvFile | Where-Object { $_ -match "^\s*PORT\s*=" } | Select-Object -First 1
        if ($Linea) { $Puerto = [int](($Linea -split "=", 2)[1].Trim()) }
    }
}

Stop-ScheduledTask -TaskName "Odoo MCP - Servidor" -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*odoo_mcp.server*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($Tunel) {
    Stop-ScheduledTask -TaskName "CloudflareTunnelOdooMCP" -ErrorAction SilentlyContinue
    Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 2

Start-ScheduledTask -TaskName "Odoo MCP - Servidor"
if ($Tunel) { Start-ScheduledTask -TaskName "CloudflareTunnelOdooMCP" }

$Fin = (Get-Date).AddSeconds($Espera)
while ((Get-Date) -lt $Fin) {
    Start-Sleep -Seconds 2
    try {
        $H = Invoke-RestMethod "http://127.0.0.1:$Puerto/healthz" -TimeoutSec 5
        if ($H.ok) {
            Write-Host ("MCP server OK on port {0}, version {1}" -f $Puerto, $H.version)
            exit 0
        }
    } catch {}
}
Write-Host "The MCP server is not responding on port $Puerto. See logs\server.log"
exit 1
