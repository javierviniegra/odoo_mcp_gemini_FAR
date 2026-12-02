# deploy/windows/instalar.ps1
#
# Installs (or re-installs) the Odoo MCP connector on the Windows server from
# this git clone, and registers its scheduled tasks. Run once, in an
# ADMINISTRATOR PowerShell, from the project folder:
#
#   cd C:\Apps
#   git clone https://github.com/javierviniegra/odoo_mcp_gemini_FAR.git OdooMCP
#   cd OdooMCP
#   powershell -ExecutionPolicy Bypass -File .\deploy\windows\instalar.ps1
#
# What it does:
#   1. Python 3.12 (winget if missing), .venv and requirements.
#   2. .env: kept if it exists; otherwise copied from the first install
#      (C:\odoo-mcp\.env) so Gemini's settings and users' sessions keep
#      working; otherwise created with new secrets (then -OdooUrl, -OdooDb and
#      -PublicUrl are required). Readable only by administrators.
#   3. End-to-end test against a fake Odoo (must print TODO OK).
#   4. Stops the first install's task ("OdooMCP") if present.
#   5. Registers "Odoo MCP - Servidor" and "Odoo MCP - Actualizar"
#      (registrar_tareas.ps1), starts the server and checks it locally and
#      through the public URL.
# The Cloudflare tunnel (task "CloudflareTunnelOdooMCP") is not touched: it
# keeps forwarding to 127.0.0.1:<PORT>.
#
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 files as ANSI.

param(
    [string]$OldDir = "C:\odoo-mcp",
    [string]$OdooUrl = "",
    [string]$OdooDb = "",
    [string]$PublicUrl = "",
    [int]$Puerto = 8050
)
$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if ($ProjectDir -match " ") { throw "The project folder must not contain spaces: $ProjectDir" }
Set-Location $ProjectDir
$env:PYTHONIOENCODING = "utf-8"

function Paso([string]$msg) { Write-Host $msg -ForegroundColor Cyan }

Paso "1) Python 3.12 and dependencies..."
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "git is not installed (winget install -e --id Git.Git), needed for the daily update" }
$PyBase = $null
try { $PyBase = (& py -3.12 -c "import sys;print(sys.executable)") 2>$null } catch {}
if (-not $PyBase) {
    winget install -e --id Python.Python.3.12 --scope machine --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + $env:Path
    $PyBase = (& py -3.12 -c "import sys;print(sys.executable)")
}
$Py = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { & $PyBase -m venv (Join-Path $ProjectDir ".venv") }
cmd.exe /c "$Py -m pip install --disable-pip-version-check -q --upgrade pip 2>&1"
cmd.exe /c "$Py -m pip install --disable-pip-version-check -q -r requirements.txt 2>&1"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Paso "2) Settings (.env)..."
$EnvFile = Join-Path $ProjectDir ".env"
$Nuevo = $false
if (Test-Path $EnvFile) {
    Write-Host "   .env already exists: kept as is."
} elseif (Test-Path (Join-Path $OldDir ".env")) {
    Copy-Item (Join-Path $OldDir ".env") $EnvFile
    Write-Host "   .env copied from $OldDir (same secrets: nothing changes in Gemini)."
} else {
    if (-not ($OdooUrl -and $OdooDb -and $PublicUrl)) {
        throw ("No .env here and none in $OldDir. If the first install is in another folder, run again with " +
            "-OldDir <that folder>; on a brand-new server pass -OdooUrl, -OdooDb and -PublicUrl.")
    }
    $ClientSecret = & $Py -c "import secrets;print(secrets.token_urlsafe(32))"
    $TokenSecret = & $Py -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
    @(
        "ODOO_URL=$OdooUrl",
        "ODOO_DB=$OdooDb",
        "PUBLIC_BASE_URL=$($PublicUrl.TrimEnd('/'))",
        "PORT=$Puerto",
        "OAUTH_CLIENT_ID=gemini-odoo",
        "OAUTH_CLIENT_SECRET=$ClientSecret",
        "TOKEN_SECRET=$TokenSecret",
        "ENABLE_WRITE_TOOLS=true"
    ) | Set-Content -Encoding ASCII $EnvFile
    $Nuevo = $true
}
if (-not (Select-String -Path $EnvFile -Pattern "^\s*PORT\s*=" -Quiet)) { Add-Content -Path $EnvFile -Value "PORT=$Puerto" }
$Yo = "$env:USERDOMAIN\$env:USERNAME"
icacls $EnvFile /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" "${Yo}:F" | Out-Null

Paso "3) End-to-end test with a fake Odoo..."
$Salida = cmd.exe /c "$Py -m tests.test_flow 2>&1"
if (-not ($Salida -match "TODO OK")) { $Salida | Select-Object -Last 30; throw "The test failed (see above)" }
Write-Host "   TODO OK"

Paso "4) Stopping the first install (task OdooMCP), if any..."
if (Get-ScheduledTask -TaskName "OdooMCP" -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName "OdooMCP" -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "OdooMCP" -Confirm:$false
    Write-Host "   Task OdooMCP removed. Folder $OldDir is no longer used; delete it when you like."
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*odoo_mcp.server*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Paso "5) Scheduled tasks and start..."
& (Join-Path $PSScriptRoot "registrar_tareas.ps1")
$ErrorActionPreference = "Continue"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "reiniciar.ps1")
if ($LASTEXITCODE -ne 0) { Write-Host "The server did not start: see logs\server.log" -ForegroundColor Red; exit 1 }

$Public = ((Get-Content $EnvFile | Where-Object { $_ -match "^\s*PUBLIC_BASE_URL\s*=" }) -split "=", 2)[1].Trim()
try {
    $H = Invoke-RestMethod "$Public/healthz" -TimeoutSec 15
    Write-Host "   Public URL OK: $Public (version $($H.version))" -ForegroundColor Green
} catch {
    Write-Host "   $Public/healthz does not answer yet (tunnel?). Check task CloudflareTunnelOdooMCP." -ForegroundColor Yellow
}

if ($Nuevo) {
    $Secret = ((Get-Content $EnvFile | Where-Object { $_ -match "^OAUTH_CLIENT_SECRET=" }) -split "=", 2)[1]
    Write-Host ""
    Write-Host "================ Gemini Business settings ================" -ForegroundColor Green
    Write-Host "Server URL ........: $Public/mcp"
    Write-Host "Authorization URL .: $Public/authorize"
    Write-Host "Token URL .........: $Public/token"
    Write-Host "Client ID .........: gemini-odoo"
    Write-Host "Client Secret .....: $Secret"
    Write-Host "Scopes ............: odoo offline_access"
}
Write-Host ""
Write-Host "Done. Logs: logs\server.log, logs\update.log. Daily update at 05:45 (task 'Odoo MCP - Actualizar')." -ForegroundColor Green
