"""Safe, validated writes to Odoo.

Every write goes through `prepare_values`, which checks each field against
Odoo's own `fields_get` metadata before anything is sent:

* the model must be in ODOO_WRITE_MODELS and the field must exist;
* blocked fields (company, archiving, followers, ...) and read-only fields are refused;
* one2many and binary fields are refused (too easy to destroy data by accident);
* many2one / many2many values may be given as ids or as names, names are
  resolved with `name_search` and must match exactly one record;
* selection values may be given as key or label;
* dates are checked (YYYY-MM-DD); a bare date on a datetime field becomes 12:00 UTC
  so the calendar day does not shift for users in UTC-12..UTC+11.

The write itself runs with the OAuth user's own credentials, so Odoo's access
rights and record rules still apply on top of all this.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Awaitable, Callable

log = logging.getLogger("odoo_mcp.writes")

Kw = Callable[..., Awaitable[Any]]  # async (model, method, args=None, kwargs=None)

REFUSED_TYPES = {"one2many", "binary", "many2one_reference", "properties", "properties_definition"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$")


class WriteError(ValueError):
    """A value Gemini sent cannot be written; the message is shown to the model."""


def parse_values(values: str | dict) -> dict:
    if isinstance(values, dict):
        return values
    try:
        parsed = json.loads(values or "{}")
    except json.JSONDecodeError as e:
        raise WriteError(f"'valores' must be a JSON object: {e}") from e
    if not isinstance(parsed, dict) or not parsed:
        raise WriteError('\'valores\' must be a non-empty JSON object, e.g. {"date_deadline": "2026-12-31"}')
    return parsed


async def resolve_name(kw: Kw, relation: str, value: Any, domain: list | None = None) -> int:
    """Turn an id or a display name into a single record id of `relation`."""
    if isinstance(value, bool):
        raise WriteError(f"Invalid reference {value!r} for {relation}")
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    # Positional args so it works whether the server calls the 2nd parameter args or domain.
    found = await kw(relation, "name_search", [text, domain or [], "ilike", 8])
    if not found:
        raise WriteError(f"No {relation} record matches '{text}'")
    exact = [r for r in found if str(r[1]).strip().lower() == text.lower()]
    if len(exact) == 1:
        return exact[0][0]
    if len(found) == 1:
        return found[0][0]
    options = ", ".join(f"{r[1]} (id {r[0]})" for r in found[:8])
    raise WriteError(f"'{text}' is ambiguous in {relation}. Options: {options}. Use the id.")


def _selection_key(field: dict, value: Any, name: str) -> str:
    options = field.get("selection") or []
    for key, label in options:
        if str(value) == str(key) or str(value).strip().lower() == str(label).strip().lower():
            return key
    allowed = ", ".join(f"{k} ({lbl})" for k, lbl in options)
    raise WriteError(f"Invalid value {value!r} for {name}. Allowed: {allowed}")


def _date_value(value: Any, ftype: str, name: str) -> Any:
    if value in (False, None, ""):
        return False
    text = str(value).strip()
    if ftype == "date":
        if not _DATE.match(text):
            raise WriteError(f"{name} needs a date as YYYY-MM-DD, got {value!r}")
        datetime.strptime(text, "%Y-%m-%d")
        return text
    if _DATE.match(text):
        datetime.strptime(text, "%Y-%m-%d")
        return f"{text} 12:00:00"
    if not _DATETIME.match(text):
        raise WriteError(f"{name} needs YYYY-MM-DD or 'YYYY-MM-DD HH:MM:SS' (UTC), got {value!r}")
    text = text.replace("T", " ")
    return text if len(text) == 19 else f"{text}:00"


async def prepare_values(
    kw: Kw,
    model: str,
    values: dict,
    *,
    write_models: list[str],
    blocked_fields: list[str],
    domains: dict[str, list] | None = None,
) -> tuple[dict, dict]:
    """Validate and convert `values` for `model.write`. Returns (vals, fields_meta)."""
    if model not in write_models:
        raise WriteError(f"Model '{model}' cannot be modified. Writable models: {', '.join(write_models)}")
    if not values:
        raise WriteError("Nothing to change")
    meta = await kw(model, "fields_get", [list(values)],
                    {"attributes": ["string", "type", "readonly", "relation", "selection"]})
    vals: dict = {}
    for name, value in values.items():
        if name in blocked_fields or name.startswith("__"):
            raise WriteError(f"Field '{name}' is protected and cannot be changed from Gemini")
        field = meta.get(name)
        if not field:
            raise WriteError(f"Field '{name}' does not exist in {model}. Use describir_modelo to see the fields")
        if field.get("readonly"):
            raise WriteError(f"Field '{name}' ({field.get('string')}) is read-only")
        ftype = field.get("type")
        if ftype in REFUSED_TYPES:
            raise WriteError(f"Field '{name}' of type {ftype} cannot be changed from Gemini")
        domain = (domains or {}).get(name)
        if ftype == "many2one":
            vals[name] = False if value in (False, None, "") else await resolve_name(kw, field["relation"], value, domain)
        elif ftype == "many2many":
            vals[name] = await _many2many(kw, field["relation"], value, name, domain)
        elif ftype == "selection":
            vals[name] = False if value in (False, None, "") else _selection_key(field, value, name)
        elif ftype in ("date", "datetime"):
            vals[name] = _date_value(value, ftype, name)
        elif ftype == "boolean":
            if not isinstance(value, bool):
                raise WriteError(f"{name} needs true or false")
            vals[name] = value
        elif ftype in ("integer",):
            vals[name] = int(value)
        elif ftype in ("float", "monetary"):
            vals[name] = float(value)
        else:  # char, text, html
            vals[name] = value
    return vals, meta


async def _many2many(kw: Kw, relation: str, value: Any, name: str, domain: list | None) -> list:
    """Accept [names or ids] (replace) or {"agregar": [...], "quitar": [...]}."""
    if isinstance(value, dict):
        cmds = []
        for item in value.get("agregar", []) or value.get("add", []):
            cmds.append((4, await resolve_name(kw, relation, item, domain)))
        for item in value.get("quitar", []) or value.get("remove", []):
            cmds.append((3, await resolve_name(kw, relation, item, domain)))
        if not cmds:
            raise WriteError(f'{name}: use a list, or {{"agregar": [...], "quitar": [...]}}')
        return cmds
    if not isinstance(value, list):
        value = [value]
    ids = [await resolve_name(kw, relation, item, domain) for item in value]
    return [(6, 0, ids)]


def _display(v: Any) -> Any:
    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], int) and isinstance(v[1], str):
        return v[1]  # many2one -> name
    return v


async def write_with_audit(kw: Kw, uid: int, model: str, record_id: int, vals: dict) -> dict:
    """Write and return {field: {antes, despues}} for every changed field."""
    fields = list(vals)
    before = await kw(model, "read", [[record_id]], {"fields": fields + ["display_name"]})
    if not before:
        raise WriteError(f"Record {model} id {record_id} does not exist or you cannot see it")
    await kw(model, "write", [[record_id], vals])
    after = (await kw(model, "read", [[record_id]], {"fields": fields + ["display_name"]}))[0]
    changes = {f: {"antes": _display(before[0].get(f)), "despues": _display(after.get(f))} for f in fields}
    log.info("WRITE uid=%s model=%s id=%s fields=%s", uid, model, record_id, ",".join(fields))
    return {"registro": after.get("display_name"), "id": record_id, "modelo": model, "cambios": changes}
