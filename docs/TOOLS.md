# Tools reference

All tools run with the Odoo user who authorized the connector. Dates are `YYYY-MM-DD`. Search domains use Odoo syntax written as JSON, e.g. `[["state","=","sale"],["amount_total",">",1000]]`.

## Read

| Tool | Parameters | Notes |
|---|---|---|
| `quien_soy` | – | Name, login, company, time zone, language |
| `buscar_contactos` | `texto`, `limite`=10 | Name, email, phone or VAT (`ilike`) |
| `buscar_pedidos_venta` | `cliente`, `estado` (draft/sent/sale/cancel), `desde`, `hasta`, `limite`=20 | Newest first |
| `buscar_facturas` | `cliente`, `tipo` (out_invoice/in_invoice/out_refund/in_refund), `estado_pago` (not_paid/partial/paid/in_payment), `desde`, `hasta`, `limite` | Posted only |
| `consultar_stock` | `producto`, `limite` | Internal locations only |
| `buscar_tareas` | `texto`, `proyecto`, `responsable`, `etapa`, `solo_vencidas`, `limite` | `solo_vencidas` = deadline before today and not in a closed stage |
| `listar_etapas` | `proyecto` or `tarea_id` | Stages linked to that project, in order |
| `buscar_registros` | `modelo`, `dominio` (JSON), `campos` (list), `limite`, `orden` | Allowed models only (`ODOO_ALLOWED_MODELS` + write models) |
| `contar_registros` | `modelo`, `dominio` | |
| `describir_modelo` | `modelo` | Technical name, label, type and relation of every field |
| `agrupar_registros` | `modelo`, `agrupar_por` (list), `sumar` (list), `dominio`, `orden`, `limite`=200 | Odoo `read_group`, one row per group with sums and `__count`. Group by date with `date:month` / `date:year`. |

## Accounting (read only)

Every accounting tool only reads, with the user's own Odoo permissions. Amounts are in the company currency; balance = debit − credit (positive = debit). Only **posted** entries count unless `incluir_borradores=true`. `compania` filters by company name (part of it); empty = every company the user can see, so give it when the group has several companies.

| Tool | Parameters | Notes |
|---|---|---|
| `balanza_comprobacion` | `desde`, `hasta`, `cuenta`, `compania`, `incluir_borradores`, `solo_con_saldo`=true | Per account: `saldo_inicial`, `cargos`, `abonos`, `saldo_final`, plus totals (they add up to 0 when the books balance). `cuenta` = code prefix (`"1"`, `"105"`) or part of the name. Like Odoo's own trial balance, income/expense accounts restart at the start of the fiscal year (read from the company's fiscal year end) and earlier years' result appears as one line *Resultados de ejercicios anteriores*. |
| `auxiliar_cuenta` | `cuenta`, `desde`, `hasta`, `tercero`, `compania`, `incluir_borradores`, `limite`=200 (max 1000) | Opening balance, each journal item with running balance, closing balance. Totals are complete even when the list is cut. |
| `estado_resultados` | `desde`, `hasta`, `compania`, `incluir_borradores` | Income, cost of sales, expenses, depreciation; gross and net profit; detail per account. |
| `balance_general` | `fecha`, `compania`, `incluir_borradores` | Assets, liabilities, equity per group and account, current-year and prior-years result; `diferencia` should be 0. |
| `antiguedad_saldos` | `tipo` (`cobrar`/`pagar`), `tercero`, `compania`, `limite`=50 | Current open amount per partner by days past due (by `date_maturity`, as of today). |
| `obtener_saldo_agrupado` | `modelo`=`account.move.line`, `dominio`, `campos`=`["debit:sum","credit:sum","balance:sum"]`, `groupby`=`["company_id"]`, `cuenta`, `desde`, `hasta`, `compania`, `incluir_borradores`, `limite`=500 | One `read_group` (no paging through journal items): debits, credits and balance per company/branch (or any grouping). With `desde` it also returns `saldo_inicial` and `saldo_final` (accumulated balance at `hasta`) per group; without `desde` the balance is already accumulated from the start. Example: bank balance per company → `cuenta="102"`, `hasta="2026-11-30"`. |
| `ver_asiento` | `asiento` (id or number, e.g. `INV/2026/00012`) | Header plus every journal item (account, partner, debit, credit, taxes, analytic distribution, matching number). |

Readable accounting models (added to the read allow-list automatically; `ENABLE_ACCOUNTING=false` removes them, `ODOO_ACCOUNTING_MODELS` replaces the list, `ODOO_EXTRA_READ_MODELS` adds more):
`account.move`, `account.move.line`, `account.account`, `account.account.tag`, `account.group`, `account.journal`, `account.tax`, `account.tax.group`, `account.tax.repartition.line`, `account.fiscal.position`, `account.payment`, `account.payment.term`, `account.payment.method.line`, `account.batch.payment`, `account.partial.reconcile`, `account.full.reconcile`, `account.reconcile.model`, `account.bank.statement`, `account.bank.statement.line`, `account.analytic.account`, `account.analytic.line`, `account.analytic.plan`, `account.analytic.distribution.model`, `account.asset`, `account.report`, `account.report.line`, `account.fiscal.year`, `account.cash.rounding`, `account.incoterms`, `budget.analytic`, `budget.line`, `res.currency`, `res.currency.rate`, `res.company`, `res.partner.bank`, `res.bank`, `l10n_mx_edi.document`. A model that is not installed just returns an Odoo error.

Useful generic queries:

| Question | Call |
|---|---|
| Journal items of an account in a month | `buscar_registros` `account.move.line`, `[["account_id.code","=like","601%"],["date",">=","2026-11-01"],["date","<=","2026-11-30"],["parent_state","=","posted"]]` |
| Expenses per analytic account | `agrupar_registros` `account.analytic.line`, `agrupar_por=["account_id"]`, `sumar=["amount"]` |
| Monthly movement of an account | `agrupar_registros` `account.move.line`, `agrupar_por=["date:month"]`, `sumar=["debit","credit","balance"]` |
| Payments received by journal | `agrupar_registros` `account.payment`, `[["payment_type","=","inbound"],["state","!=","draft"]]`, `agrupar_por=["journal_id"]`, `sumar=["amount"]` |
| What reconciles an invoice | `ver_asiento` (look at `matching_number`), or `buscar_registros` `account.partial.reconcile` |

**Odoo permissions.** The tools see exactly what the connected Odoo user sees. To read the whole accounting the user needs at least *Accounting: Read-only / Auditor* (Settings → Users → the user → Accounting), and access to every company to be queried. With only *Invoicing* rights, journal items, accounts and reports outside invoices may be refused by Odoo.

## Write

### `modificar_tarea`

Change a project task. Only the parameters given are changed.

| Parameter | Example | Effect |
|---|---|---|
| `tarea` | `"Instalar cocina"` or `"1532"` | Task by id or name. If the name matches several tasks the tool lists them and asks for the id. |
| `proyecto` | `"Aperturas"` | Narrows the name search |
| `etapa` | `"En progreso"` | Stage **of the task's own project** (several projects may have a stage with the same name) |
| `fecha_limite` | `"2026-12-31"` / `"quitar"` | Deadline; `quitar` clears it. On a datetime field a bare date is stored as 12:00 UTC so the day does not shift in Mexico. |
| `responsables` | `["Ana López", "Luis Pérez"]` | Replaces the assignees |
| `prioridad` | `"alta"` / `"normal"` | Highest / lowest priority value of the field |
| `agregar_etiquetas` | `["Urgente"]` | Adds tags, keeps the existing ones |
| `nuevo_nombre` | `"Instalar cocina — sucursal Polanco"` | Renames |

Returns `{registro, id, modelo, cambios: {campo: {antes, despues}}, url}`.

### `actualizar_registro`

`modelo`, `registro_id`, `valores` (JSON object of technical field → new value). For anything `modificar_tarea` does not cover (e.g. a custom field `x_studio_...`, a CRM stage, a partner's phone).

| Field type | Accepted value |
|---|---|
| char / text / html | string |
| integer / float / monetary | number |
| boolean | `true` / `false` |
| date | `"2026-12-31"` |
| datetime | `"2026-12-31"` (→ 12:00 UTC) or `"2026-12-31 18:00:00"` (UTC) |
| selection | key or label, e.g. `"1"` or `"High"` |
| many2one | id or exact/unique name, e.g. `"En progreso"`; `false` clears it |
| many2many | list (replaces), or `{"agregar": [...], "quitar": [...]}` |
| one2many, binary | refused |

Refused with a clear message, and nothing is sent to Odoo, when: the model is not in `ODOO_WRITE_MODELS`; a field does not exist, is read-only or is in `ODOO_BLOCKED_FIELDS`; a name matches no record or several; a selection value or date is invalid.

Examples:

```json
{"stage_id": "Won"}                                   // crm.lead
{"phone": "+52 55 1234 5678", "email": "a@b.mx"}      // res.partner
{"tag_ids": {"agregar": ["VIP"]}}                     // res.partner (category_id) / project.task (tag_ids)
{"x_studio_sucursal": "Polanco"}                       // a Studio field
```

### `crear_oportunidad`, `agregar_nota`

`crear_oportunidad(titulo, cliente, correo, telefono, ingreso_esperado, descripcion)` creates a CRM opportunity (links an existing partner by name when found). `agregar_nota(modelo, registro_id, mensaje)` posts an internal note.

## Adding a tool

Add an `@mcp.tool` function in `odoo_mcp/server.py` (read tools with `annotations=RO`; write tools inside `if settings.enable_write_tools:` with `annotations=WRITE`, going through `prepare_values` + `write_with_audit`), add a check in `tests/test_flow.py`, push. Re-verify the connector in Gemini if the new tool does not appear.
