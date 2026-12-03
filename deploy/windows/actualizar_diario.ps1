# deploy/windows/actualizar_diario.ps1
#
# Daily automatic update (same idea as Dashboards Fonda and Central de
# Reportes). Fetches GitHub; only when main has new commits it:
#   1. moves the code to origin/main (git reset --hard; .env and logs are
#      gitignored and never touched),
#   2. installs requirements,
#   3. runs the end-to-end test (python -m tests.test_flow must print TODO OK),
#   4. restarts the server and waits for /healthz to report the new commit.
# If any step fails it ROLLS BACK to the previous commit, reinstalls its
# requirements, restarts, and marks the run FAILED (exit code 1, visible in
# Task Scheduler). A commit that failed is skipped on later days until a newer
# commit is pushed (logs\update_failed.txt).
# Nothing new: logs it and exits, the server is not touched.
#
# Summary in logs\update.log; full output of each run in
# logs\update_<date>.log (kept 30 days).
#
# Registered by registrar_tareas.ps1 as "Odoo MCP - Actualizar".
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 files as ANSI.

param([switch]$Forzar)

$ProjectDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$LogDir = Join-Path $ProjectDir "logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Log = Join-Path $LogDir "update.log"
$Marca = Get-Date -Format "yyyyMMdd_HHmmss"
$Detalle = Join-Path $LogDir "update_$Marca.log"
$FallidoFile = Join-Path $LogDir "update_failed.txt"
$SafeDir = $ProjectDir -replace '\\', '/'
$Py = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$Reiniciar = Join-Path $ProjectDir "deploy\windows\reiniciar.ps1"
$Puerto = 8050
$EnvFile = Join-Path $ProjectDir ".env"
if (Test-Path $EnvFile) {
    $Linea = Get-Content $EnvFile | Where-Object { $_ -match "^\s*PORT\s*=" } | Select-Object -First 1
    if ($Linea) { $Puerto = [int](($Linea -split "=", 2)[1].Trim()) }
}

function Escribir([string]$msg) {
    Add-Content -Path $Log -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg)
}
# Native commands through cmd.exe so their stderr goes to the log file instead
# of becoming PowerShell errors (Windows PowerShell 5.1). Paths are unquoted on
# purpose: the project folder cannot contain spaces (checked below), and nested
# quotes inside cmd /c are fragile.
function Ejecutar([string]$cmd) {
    Add-Content -Path $Detalle -Value ">> $cmd"
    cmd.exe /c "$cmd >> $Detalle 2>&1"
    return $LASTEXITCODE
}
# Named GitRun, not Git: PowerShell function names are case-insensitive, so a
# function called Git would also replace every plain "git" command below.
function GitRun([string]$gitArgs) { return Ejecutar "git -c safe.directory=$SafeDir $gitArgs" }

if ($ProjectDir -match " ") { Escribir "FAILED: the project folder must not contain spaces"; exit 1 }
$env:PYTHONIOENCODING = "utf-8"
Set-Location $ProjectDir
if ((GitRun "fetch origin main") -ne 0) { Escribir "FAILED: git fetch (see $Detalle)"; exit 1 }
$Local = "$(git.exe -c "safe.directory=$SafeDir" rev-parse HEAD)".Trim()
$Remoto = "$(git.exe -c "safe.directory=$SafeDir" rev-parse origin/main)".Trim()
if ($Local -notmatch '^[0-9a-f]{40}$' -or $Remoto -notmatch '^[0-9a-f]{40}$') {
    Escribir "FAILED: could not read the local or remote commit (git rev-parse)"; exit 1
}
if ($Local -eq $Remoto) {
    Escribir ("No changes ({0})" -f $Local.Substring(0, 7))
    Remove-Item $Detalle -ErrorAction SilentlyContinue
    exit 0
}
if (-not $Forzar -and (Test-Path $FallidoFile) -and ((Get-Content $FallidoFile -Raw).Trim() -eq $Remoto)) {
    Escribir ("Skipped {0}: it failed before; push a fix (or run with -Forzar)" -f $Remoto.Substring(0, 7))
    exit 1
}

Escribir ("Updating {0} -> {1}" -f $Local.Substring(0, 7), $Remoto.Substring(0, 7))
$Error1 = $null
if ((GitRun "reset --hard origin/main") -ne 0) { $Error1 = "git reset" }
elseif ((Ejecutar "$Py -m pip install --disable-pip-version-check -q -r requirements.txt") -ne 0) { $Error1 = "pip install" }
else {
    Ejecutar "$Py -m tests.test_flow" | Out-Null
    if (-not (Select-String -Path $Detalle -Pattern "TODO OK" -SimpleMatch -Quiet)) { $Error1 = "tests (no TODO OK)" }
}
if (-not $Error1) {
    Ejecutar "powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Reiniciar" | Out-Null
    $Version = $null
    try { $Version = (Invoke-RestMethod "http://127.0.0.1:$Puerto/healthz" -TimeoutSec 5).version } catch {}
    if ($Version -ne $Remoto.Substring(0, 7)) { $Error1 = "server not healthy after restart (version '$Version')" }
}

if ($Error1) {
    Escribir ("FAILED at {0}: {1}. Rolling back to {2} (see {3})" -f $Remoto.Substring(0, 7), $Error1, $Local.Substring(0, 7), $Detalle)
    GitRun "reset --hard $Local" | Out-Null
    Ejecutar "$Py -m pip install --disable-pip-version-check -q -r requirements.txt" | Out-Null
    if ((Ejecutar "powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Reiniciar") -eq 0) { Escribir ("Rolled back, running {0}" -f $Local.Substring(0, 7)) }
    else { Escribir "ROLLBACK DID NOT START THE SERVER: check logs\server.log now" }
    Set-Content -Path $FallidoFile -Value $Remoto
    exit 1
}

Remove-Item $FallidoFile -ErrorAction SilentlyContinue
Get-ChildItem $LogDir -Filter "update_2*.log" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-30) } |
    Remove-Item -ErrorAction SilentlyContinue
Escribir ("Done, running {0}" -f $Remoto.Substring(0, 7))
exit 0
