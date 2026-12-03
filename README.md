# Odoo MCP for Gemini

Remote [MCP](https://modelcontextprotocol.io) server that lets **Gemini Enterprise – Business edition** read and update Grupo Fonda Argentina's **Odoo 18 Enterprise** (Odoo.sh). Each person connects with **their own Odoo user** through OAuth 2.0, so Gemini sees and changes only what that person can see and change in Odoo.

- Repo: https://github.com/javierviniegra/odoo_mcp_gemini_FAR
- Production: `https://mcp.rodiva.mx/mcp` (Windows 11 app server, port **8050**, published through a Cloudflare Tunnel). Setup and operations: [`docs/PRODUCTION_SETUP.md`](docs/PRODUCTION_SETUP.md).
- Health: `https://mcp.rodiva.mx/healthz` → `{"ok": true, "version": "<git commit>"}`.

```
Gemini Business ──HTTPS──► Cloudflare ──tunnel──► 127.0.0.1:8050 (this server) ──JSON-RPC──► Odoo.sh
   1. /authorize  → sign-in page: Odoo login + password or API key (checked against Odoo)
   2. /token      → encrypted access / refresh tokens (no database)
   3. /mcp        → tools, run with that user's Odoo credentials
```

## Tools

Names and descriptions are in Spanish on purpose: they are what Gemini reads and the language the team uses with it. Full reference with parameters and examples: [`docs/TOOLS.md`](docs/TOOLS.md).

| Tool | Kind | What it does |
|---|---|---|
| `quien_soy` | read | Connected Odoo user and company |
| `buscar_contactos` | read | Partners by name, email, phone or tax id |
| `buscar_pedidos_venta` | read | Sales orders by customer, state and dates |
| `buscar_facturas` | read | Posted invoices / bills by partner, payment state and dates |
| `consultar_stock` | read | On-hand quantity per product and internal location |
| `buscar_tareas` | read | Project tasks by name, project, assignee, stage; overdue only |
| `listar_etapas` | read | Stages available in a project (before moving a task) |
| `buscar_registros` / `contar_registros` / `describir_modelo` | read | Generic search, count and field list on the allowed models |
| `agrupar_registros` | read | Totals grouped by any field or by month/year (Odoo `read_group`, like a pivot table) |
| `balanza_comprobacion` | read | Trial balance: opening balance, debits, credits, closing balance per account |
| `auxiliar_cuenta` | read | General ledger of an account (or code prefix) with running balance |
| `estado_resultados` / `balance_general` | read | Profit and loss for a period / balance sheet at a date |
| `antiguedad_saldos` | read | Receivables or payables aging by partner (not due, 1-30, 31-60, 61-90, 90+) |
| `obtener_saldo_agrupado` | read | Debits, credits and accumulated balance of any account grouped by company/branch (or any field) in one `read_group` call |
| `ver_asiento` | read | One journal entry or invoice with all its journal items |
| `modificar_tarea` | write | Change a task's stage, deadline, assignees, priority, tags or name |
| `actualizar_registro` | write | Change any field of a record in the writable models (validated) |
| `crear_oportunidad` | write | Create a CRM opportunity |
| `agregar_nota` | write | Internal note in a record's chatter |

### How writes are kept safe

1. **Odoo's own permissions** – every call runs with the OAuth user's credentials, so access rights and record rules apply.
2. **Writable models** – only `ODOO_WRITE_MODELS` (default `project.task`, `crm.lead`, `res.partner`). Accounting is **read only**: its models are readable (entries, journal items, chart of accounts, journals, taxes, payments, reconciliations, bank statements, analytic, assets, budgets, currencies, CFDI documents) but never writable.
3. **Field validation before sending anything** (`odoo_mcp/writes.py`, using Odoo's `fields_get`): unknown, read-only and protected fields (`ODOO_BLOCKED_FIELDS`: company, archiving, followers, audit fields…) are refused; one2many and binary fields are refused; relations are resolved by name and must match exactly one record (a task's stage is looked up **inside the task's own project**); selection values and dates are checked.
4. **Audit** – each write returns the previous and new value of every field, logs `WRITE uid=… model=… id=… fields=…` in `logs/server.log`, and tracked fields also appear in the record's chatter.
5. **Confirmation** – the tool descriptions tell Gemini to confirm with the user before writing; Gemini also sees the MCP `readOnlyHint=false` annotation.
6. **Kill switch** – `ENABLE_WRITE_TOOLS=false` in `.env` hides every write tool.

## Structure

```
odoo_mcp/server.py        FastMCP app: tools, OAuth routes, /healthz (reports the git commit)
odoo_mcp/writes.py        validation and audited writes
odoo_mcp/accounting.py    read-only accounting reports (trial balance, ledger, P&L, balance sheet, aging)
odoo_mcp/oauth.py         /authorize, /token, metadata, Fernet-encrypted codes and tokens
odoo_mcp/odoo_client.py   Odoo JSON-RPC client
odoo_mcp/config.py        settings from environment / .env
tests/test_flow.py        end-to-end test with a fake Odoo (OAuth, MCP, writes); prints TODO OK
deploy/windows/           install, scheduled tasks, restart, daily update with rollback, Cloudflare tunnel
docs/                     PRODUCTION_SETUP.md, TOOLS.md, DECISIONS.md
```

## Local setup (dev)

```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env                     # then fill it in
.venv\Scripts\python.exe -m tests.test_flow  # must end with TODO OK
.venv\Scripts\python.exe -m odoo_mcp.server  # http://127.0.0.1:8050
```

Python 3.12, `mcp` SDK 1.x (`mcp>=1.25,<2`). Tests need no Odoo and no network.

## Making changes

1. Change code, run `python -m tests.test_flow` (add a check for any new tool).
2. Record non-obvious choices in [`docs/DECISIONS.md`](docs/DECISIONS.md).
3. Push to `main`. The server deploys it the next morning at 05:45 (task **Odoo MCP - Actualizar**): fetch → install requirements → run the test → restart → check `/healthz` reports the new commit. If any step fails it rolls back to the previous commit by itself and logs `FAILED` in `logs/update.log`. To deploy at once, run the update by hand (see PRODUCTION_SETUP).

Gemini reads the tool list when the connector is (re)verified; after adding or renaming tools, open Gemini Business → Connected apps → the Odoo connector and verify it again if the new tool does not show up.

## Security notes

- Secrets live only in the server's `.env` (gitignored, readable by administrators only). This repo is public and contains none.
- Tokens are Fernet blobs (AES-128 + HMAC) with the user's uid, login and Odoo secret; nothing is stored server-side. Access tokens last 1 h; refresh tokens 30 days and are re-validated against Odoo on every refresh, so a changed password or revoked API key ends access within an hour.
- Only Google's redirect URI and the configured client id/secret are accepted; PKCE S256 is honoured when sent.
- Rotating `TOKEN_SECRET` signs everyone out; rotating `OAUTH_CLIENT_SECRET` requires updating it in Gemini.
