# deploy/windows/registrar_tareas.ps1
#
# Registers (or updates) the two Windows Scheduled Tasks of the Odoo MCP
# connector. Run in an ADMINISTRATOR PowerShell; safe to run again (-Force).
# instalar.ps1 calls it, so normally you never run it by hand.
#
#   1. "Odoo MCP - Servidor":    at startup, runs the MCP server
#      (python -m odoo_mcp.server, log in logs\server.log). Restarted by Task
#      Scheduler every minute if it stops.
#   2. "Odoo MCP - Actualizar":  daily at 05:45, deploys what was pushed to
#      GitHub (deploy\windows\actualizar_diario.ps1; log in logs\update.log).
#
# Both run as the current user with logon type S4U: whether or not anyone is
# logged on, without storing a password.
#
# ASCII only on purpose: Windows PowerShell 5.1 reads .ps1 files as ANSI.

param([string]$HoraActualizacion = "05:45")
$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if ($ProjectDir -match " ") { throw "The project folder must not contain spaces: $ProjectDir" }
$Py = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$LogDir = Join-Path $ProjectDir "logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null

$Usuario = "$env:USERDOMAIN\$env:USERNAME"
$Principal = New-ScheduledTaskPrincipal -UserId $Usuario -LogonType S4U -RunLevel Highest

# 1. MCP server at startup (long-running process).
$Servidor = New-ScheduledTaskAction -Execute "cmd.exe" `
    -Argument "/c set PYTHONIOENCODING=utf-8&& $Py -m odoo_mcp.server >> $LogDir\server.log 2>&1" -WorkingDirectory $ProjectDir
$AjustesServidor = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Odoo MCP - Servidor" -Action $Servidor -Trigger (New-ScheduledTaskTrigger -AtStartup) `
    -Principal $Principal -Settings $AjustesServidor -Force | Out-Null

# 2. Daily update from GitHub.
$Actualizar = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $ProjectDir 'deploy\windows\actualizar_diario.ps1')`"" `
    -WorkingDirectory $ProjectDir
$AjustesActualizar = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "Odoo MCP - Actualizar" -Action $Actualizar `
    -Trigger (New-ScheduledTaskTrigger -Daily -At $HoraActualizacion) `
    -Principal $Principal -Settings $AjustesActualizar -Force | Out-Null

Get-ScheduledTask -TaskName "Odoo MCP*" | Format-Table TaskName, State -AutoSize
