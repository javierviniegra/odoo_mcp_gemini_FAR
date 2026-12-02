# Production setup

| | |
|---|---|
| App server | Windows 11, `C:\Apps\OdooMCP`, Python 3.12 virtualenv, port **8050** (localhost only) |
| Public URL | **`https://mcp.rodiva.mx`** through Cloudflare Tunnel `odoo-mcp` (`C:\cloudflared\config.yml`); no open ports, Apache untouched |
| Odoo | Odoo.sh production database (URL and database name live in `.env`) |
| Scheduled tasks | **Odoo MCP - Servidor** (startup, restarts itself), **Odoo MCP - Actualizar** (daily 05:45), **CloudflareTunnelOdooMCP** (startup) |
| Logs | `logs\server.log` (incl. `WRITE` audit lines), `logs\update.log` (+ `logs\update_<date>.log`), `C:\cloudflared\logs\tunel.log` |

Every step says where it runs. "Admin PowerShell" = PowerShell opened with *Run as administrator* on the app server.

## 1. First install / move from `C:\odoo-mcp` (admin PowerShell)

```powershell
cd C:\Apps
git clone https://github.com/javierviniegra/odoo_mcp_gemini_FAR.git OdooMCP
cd OdooMCP
powershell -ExecutionPolicy Bypass -File .\deploy\windows\instalar.ps1
```

`instalar.ps1` creates the virtualenv, reuses `C:\odoo-mcp\.env` when it exists (same secrets: nothing to change in Gemini, nobody signs in again), runs the end-to-end test, removes the old task `OdooMCP`, registers the two tasks, starts the server and checks `http://127.0.0.1:8050/healthz` and `https://mcp.rodiva.mx/healthz`. Safe to run again.

On a brand-new server without an old `.env`, pass the values and it prints the Gemini settings at the end:

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\windows\instalar.ps1 -OdooUrl https://<company>.odoo.com -OdooDb <production-db-name> -PublicUrl https://mcp.rodiva.mx
```

## 2. HTTPS (only when rebuilding the tunnel)

Domain `rodiva.mx` is on Cloudflare (Free). To recreate the tunnel and its task:

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\windows\instalar_tunel.ps1 -Hostname mcp.rodiva.mx
```

## 3. Gemini Business (admin console, once)

business.gemini.google → Settings & help → team → Manage team → Connected apps → **Add MCP Server**:

| Field | Value |
|---|---|
| Server URL | `https://mcp.rodiva.mx/mcp` |
| Authentication | OAuth 2.0 |
| Authorization URL | `https://mcp.rodiva.mx/authorize` |
| Token URL | `https://mcp.rodiva.mx/token` |
| Client ID | `gemini-odoo` (`OAUTH_CLIENT_ID`) |
| Client Secret | `OAUTH_CLIENT_SECRET` from `.env` |
| Scopes | `odoo offline_access` |

Copy the secret to the clipboard on the server:
`(Get-Content C:\Apps\OdooMCP\.env | Select-String "OAUTH_CLIENT_SECRET=").ToString().Split("=",2)[1] | Set-Clipboard`

Verify Auth → sign in with an Odoo login and password (or API key) → Continue → Add → **enable** the connector.

## 4. Daily update

Task **Odoo MCP - Actualizar** runs `deploy\windows\actualizar_diario.ps1` at 05:45:

1. `git fetch`; no new commit on `main` → logs `No changes` and stops.
2. `git reset --hard origin/main` (`.env`, `logs`, `.venv` are gitignored), `pip install -r requirements.txt`.
3. `python -m tests.test_flow` must print `TODO OK`.
4. Restart (`reiniciar.ps1`) and `/healthz` must report the new commit.
5. Any failure → back to the previous commit, reinstall, restart, `FAILED ... Rolling back` in `logs\update.log`, exit code 1 (Task Scheduler shows it). That commit is skipped on later days until a newer one is pushed.

Deploy now instead of waiting (admin PowerShell):

```powershell
Start-ScheduledTask "Odoo MCP - Actualizar"; Start-Sleep 60; Get-Content C:\Apps\OdooMCP\logs\update.log -Tail 5
```

Retry a commit that failed: `powershell -ExecutionPolicy Bypass -File C:\Apps\OdooMCP\deploy\windows\actualizar_diario.ps1 -Forzar`.

## 5. Day to day

| Task | Command (admin PowerShell, in `C:\Apps\OdooMCP`) |
|---|---|
| Restart server | `powershell -ExecutionPolicy Bypass -File .\deploy\windows\reiniciar.ps1` (add `-Tunel` to restart the tunnel too) |
| Running version | open `https://mcp.rodiva.mx/healthz` |
| Recent writes | `Select-String -Path logs\server.log -Pattern "WRITE uid" \| Select-Object -Last 20` |
| Turn writes off | `ENABLE_WRITE_TOOLS=false` in `.env`, then restart |
| Sign everyone out | new `TOKEN_SECRET` in `.env`, then restart |

Keep the server from sleeping (Settings → System → Power → Sleep: Never): Gemini can only reach Odoo while it is on.
