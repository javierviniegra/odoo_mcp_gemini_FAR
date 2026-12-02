# Decisions

Newest first.

## 2026-12-02 — Write tools, GitHub and daily self-update

- **Write tools.** Gemini asked for a way to change stages, deadlines and native fields. Added `modificar_tarea` (task-shaped, the common case) and `actualizar_registro` (generic, any field of a writable model), plus `buscar_tareas` and `listar_etapas` so Gemini can find the task and the valid stage first.
- **Validation before writing, not after.** Every value is checked against Odoo's `fields_get` (exists, not read-only, not protected, not one2many/binary, valid selection/date, relation name resolves to exactly one record). A refused change never reaches Odoo. Odoo's access rights still apply on top, because writes use the user's own credentials.
- **Writable models are an allow-list** (`project.task`, `crm.lead`, `res.partner`); accounting, sales and stock stay read-only until there is a concrete need.
- **Stage names are resolved inside the task's project.** Several projects share stage names ("En progreso"); a global name search would move the task to another project's stage.
- **Bare dates on datetime fields become 12:00 UTC.** Odoo 17+ made `project.task.date_deadline` a datetime; midnight UTC would show as the previous day in Mexico (UTC-6).
- **Repo public** like the other `_FAR` repos: it holds no secrets, and the server can `git fetch` without stored credentials.
- **Daily update at 05:45** (Dashboards Fonda's runs at 05:30), same pattern as Dashboards Fonda / Central de Reportes, plus: the end-to-end test must pass before restarting, `/healthz` must report the new commit after restarting, and any failure rolls back to the previous commit automatically. A failed commit is skipped until a newer one is pushed.
- **Install moved to `C:\Apps\OdooMCP`** (git clone, like the other apps) from the first hand-copied install in `C:\odoo-mcp`; the installer copies the old `.env`, so Gemini's settings and users' sessions are unchanged.

## 2026-12-01 — Hosting

- **Own server + Cloudflare Tunnel** instead of Cloud Run (needed a card) or Apache + Let's Encrypt (would change the shared Apache and open ports 80/443). The tunnel needs no open ports and does not touch Apache. `rodiva.mx` DNS moved from IONOS to Cloudflare with every existing record kept as "DNS only" (Microsoft 365 mail, IONOS web redirect).
- **Gemini Business only.** Custom MCP connectors in the consumer Gemini app work only for personal US accounts; the team uses Gemini Business.

## 2026-11-26 — Design

- **The server is its own OAuth authorization server.** Gemini Business requires a pre-registered OAuth client (authorization URL, token URL, client id/secret; redirect `https://vertexaisearch.cloud.google.com/oauth-redirect`) and Streamable HTTP. A small built-in authorization server avoids a separate IdP and maps each Gemini user to their own Odoo user.
- **Stateless tokens** (Fernet-encrypted, holding the Odoo credentials): no database, survives restarts and updates; refresh re-validates against Odoo.
- **Odoo JSON-RPC (`/jsonrpc`, `execute_kw`)**: available on Odoo 18 / Odoo.sh; accepts the user's password or an API key (API key required with 2FA or Google sign-in).
