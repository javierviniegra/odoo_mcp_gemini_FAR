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
