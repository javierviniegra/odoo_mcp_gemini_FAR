"""Read-only accounting reports built on Odoo's read_group.

Everything here only reads (search_read / read_group), with the OAuth user's
own credentials, so Odoo's accounting access rights and multi-company rules
apply. Amounts are in each company's currency (account.move.line `balance`,
`debit`, `credit`), and by default only posted entries are counted.

Conventions (same as Odoo's own Trial Balance):
* balance = debit - credit (positive = debit balance);
* balance-sheet accounts carry their whole history into the opening balance;
* income/expense accounts restart at the beginning of the fiscal year; the
  profit of earlier years shows as "Resultados de ejercicios anteriores".
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Awaitable, Callable

Kw = Callable[..., Awaitable[Any]]  # async (model, method, args=None, kwargs=None)

# Odoo 18 account.account.account_type
TIPOS = {
    "asset_receivable": "Por cobrar",
    "asset_cash": "Bancos y caja",
    "asset_current": "Activo circulante",
    "asset_non_current": "Activo no circulante",
    "asset_prepayments": "Pagos anticipados",
    "asset_fixed": "Activo fijo",
    "liability_payable": "Por pagar",
    "liability_credit_card": "Tarjetas de crédito",
    "liability_current": "Pasivo a corto plazo",
    "liability_non_current": "Pasivo a largo plazo",
    "equity": "Capital",
    "equity_unaffected": "Utilidades del ejercicio actual",
    "income": "Ingresos",
    "income_other": "Otros ingresos",
    "expense": "Gastos",
    "expense_depreciation": "Depreciación",
    "expense_direct_cost": "Costo de ventas",
    "off_balance": "Cuentas de orden",
}
RESULTADOS = {"income", "income_other", "expense", "expense_depreciation", "expense_direct_cost"}
ACTIVO = ["asset_receivable", "asset_cash", "asset_current", "asset_prepayments", "asset_non_current", "asset_fixed"]
PASIVO = ["liability_payable", "liability_credit_card", "liability_current", "liability_non_current"]
CAPITAL = ["equity", "equity_unaffected"]
INGRESOS = ["income", "income_other"]
COSTOS_GASTOS = ["expense_direct_cost", "expense", "expense_depreciation"]


class AccountingError(ValueError):
    """Bad parameters; the message is shown to the model."""


def _r(x: float) -> float:
    return round(x or 0.0, 2) + 0.0  # + 0.0 turns -0.0 into 0.0


def _fecha(texto: str, nombre: str) -> date:
    try:
        return date.fromisoformat(str(texto).strip())
    except ValueError as e:
        raise AccountingError(f"'{nombre}' debe tener formato AAAA-MM-DD (recibí {texto!r})") from e


def base_domain(compania: str = "", incluir_borradores: bool = False) -> list:
    states = ["posted", "draft"] if incluir_borradores else ["posted"]
    domain: list = [("parent_state", "in", states)]
    if compania:
        domain.append(("company_id", "ilike", compania))
    return domain


async def cuentas(kw: Kw) -> dict[int, dict]:
    """Chart of accounts the user can see: {id: {codigo, nombre, tipo}}."""
    rows = await kw("account.account", "search_read", [[]], {"fields": ["code", "name", "account_type"]})
    return {r["id"]: {"codigo": r.get("code") or "", "nombre": r.get("name") or "", "tipo": r.get("account_type") or ""}
            for r in rows}


def filtrar_cuentas(plan: dict[int, dict], cuenta: str) -> list[int]:
    """Accounts whose code starts with `cuenta`, or whose name contains it."""
    text = str(cuenta).strip()
    if not text:
        return list(plan)
    low = text.lower()
    ids = [i for i, a in plan.items() if a["codigo"].startswith(text)]
    if not ids:
        ids = [i for i, a in plan.items() if low in a["nombre"].lower()]
    if not ids:
        raise AccountingError(f"No encontré ninguna cuenta cuyo código empiece con '{text}' o cuyo nombre lo contenga")
    return ids


async def saldos(kw: Kw, domain: list) -> dict[int, dict]:
    """{account_id: {debe, haber, saldo}} for the journal items in `domain`."""
    rows = await kw("account.move.line", "read_group", [domain, ["debit:sum", "credit:sum", "balance:sum"],
                                                        ["account_id"]], {"lazy": False})
    out: dict[int, dict] = {}
    for row in rows:
        acc = row.get("account_id")
        if not acc:
            continue
        out[acc[0]] = {"debe": row.get("debit") or 0.0, "haber": row.get("credit") or 0.0,
                       "saldo": row.get("balance") or 0.0}
    return out


async def inicio_ejercicio(kw: Kw, uid: int, dia: date) -> date:
    """First day of the fiscal year that contains `dia`, from the user's company settings
    (fiscalyear_last_month / fiscalyear_last_day); 1 January when unknown."""
    last_month, last_day = 12, 31
    try:
        user = await kw("res.users", "read", [[uid]], {"fields": ["company_id"]})
        company_id = user[0]["company_id"][0] if user and user[0].get("company_id") else None
        if company_id:
            comp = await kw("res.company", "read", [[company_id]], {"fields": ["fiscalyear_last_month",
                                                                              "fiscalyear_last_day"]})
            if comp:
                last_month = int(comp[0].get("fiscalyear_last_month") or 12)
                last_day = int(comp[0].get("fiscalyear_last_day") or 31)
    except Exception:  # noqa: BLE001 - a missing field must not break the report
        pass

    def end_of(year: int) -> date:
        for candidate in range(min(last_day, 31), 27, -1):  # e.g. 29 Feb -> 28 Feb in common years
            try:
                return date(year, last_month, candidate)
            except ValueError:
                continue
        return date(year, last_month, 28)

    end = end_of(dia.year)
    if dia > end:
        return end + timedelta(days=1)
    return end_of(dia.year - 1) + timedelta(days=1)


def _fila(acc_id: int, plan: dict[int, dict]) -> dict:
    a = plan.get(acc_id, {"codigo": "", "nombre": f"Cuenta {acc_id}", "tipo": ""})
    return {"cuenta_id": acc_id, "codigo": a["codigo"], "cuenta": a["nombre"], "tipo": TIPOS.get(a["tipo"], a["tipo"])}


async def balanza(kw: Kw, uid: int, desde: str, hasta: str, cuenta: str = "", compania: str = "",
                  incluir_borradores: bool = False, solo_con_saldo: bool = True) -> dict:
    d1, d2 = _fecha(desde, "desde"), _fecha(hasta, "hasta")
    if d2 < d1:
        raise AccountingError("'hasta' no puede ser anterior a 'desde'")
    plan = await cuentas(kw)
    ids = filtrar_cuentas(plan, cuenta)
    base = base_domain(compania, incluir_borradores)
    if cuenta:
        base.append(("account_id", "in", ids))
    fy = await inicio_ejercicio(kw, uid, d1)
    antes = await saldos(kw, base + [("date", "<", d1.isoformat())])
    ejercicio = await saldos(kw, base + [("date", ">=", fy.isoformat()), ("date", "<", d1.isoformat())])
    periodo = await saldos(kw, base + [("date", ">=", d1.isoformat()), ("date", "<=", d2.isoformat())])

    filas, no_distribuido = [], 0.0
    for acc_id in sorted(set(antes) | set(periodo), key=lambda i: (plan.get(i, {}).get("codigo", ""), i)):
        es_resultados = plan.get(acc_id, {}).get("tipo") in RESULTADOS
        inicial = antes.get(acc_id, {}).get("saldo", 0.0)
        if es_resultados:
            del_ejercicio = ejercicio.get(acc_id, {}).get("saldo", 0.0)
            no_distribuido += inicial - del_ejercicio
            inicial = del_ejercicio
        mov = periodo.get(acc_id, {"debe": 0.0, "haber": 0.0, "saldo": 0.0})
        fila = {**_fila(acc_id, plan), "saldo_inicial": _r(inicial), "cargos": _r(mov["debe"]),
                "abonos": _r(mov["haber"]), "saldo_final": _r(inicial + mov["saldo"])}
        if solo_con_saldo and not any(fila[k] for k in ("saldo_inicial", "cargos", "abonos", "saldo_final")):
            continue
        filas.append(fila)
    if _r(no_distribuido):
        filas.append({"cuenta_id": None, "codigo": "", "cuenta": "Resultados de ejercicios anteriores (no distribuidos)",
                      "tipo": TIPOS["equity_unaffected"], "saldo_inicial": _r(no_distribuido), "cargos": 0.0,
                      "abonos": 0.0, "saldo_final": _r(no_distribuido)})
    totales = {k: _r(sum(f[k] for f in filas)) for k in ("saldo_inicial", "cargos", "abonos", "saldo_final")}
    return {"desde": d1.isoformat(), "hasta": d2.isoformat(), "inicio_ejercicio": fy.isoformat(),
            "solo_publicados": not incluir_borradores, "compania": compania or "todas las permitidas",
            "nota": "Saldo = cargos - abonos (positivo deudor, negativo acreedor), en la moneda de la compañía.",
            "cuentas": filas, "totales": totales}


async def auxiliar(kw: Kw, uid: int, cuenta: str, desde: str, hasta: str, tercero: str = "", compania: str = "",
                   incluir_borradores: bool = False, limite: int = 200) -> dict:
    if not str(cuenta).strip():
        raise AccountingError("Indica la cuenta (código, prefijo de código o nombre)")
    d1, d2 = _fecha(desde, "desde"), _fecha(hasta, "hasta")
    plan = await cuentas(kw)
    ids = filtrar_cuentas(plan, cuenta)
    base = base_domain(compania, incluir_borradores) + [("account_id", "in", ids)]
    if tercero:
        base.append(("partner_id", "ilike", tercero))
    fy = await inicio_ejercicio(kw, uid, d1)
    antes = await saldos(kw, base + [("date", "<", d1.isoformat())])
    ejercicio = await saldos(kw, base + [("date", ">=", fy.isoformat()), ("date", "<", d1.isoformat())])
    inicial = sum((ejercicio if plan.get(i, {}).get("tipo") in RESULTADOS else antes).get(i, {}).get("saldo", 0.0)
                  for i in ids)
    dom = base + [("date", ">=", d1.isoformat()), ("date", "<=", d2.isoformat())]
    total = await kw("account.move.line", "search_count", [dom])
    rows = await kw("account.move.line", "search_read", [dom], {
        "fields": ["date", "move_name", "journal_id", "account_id", "partner_id", "name", "ref",
                   "debit", "credit", "balance", "analytic_distribution", "parent_state"],
        "order": "date asc, move_name asc, id asc", "limit": max(1, min(int(limite), 1000)),
    })
    corrido, movs = inicial, []
    for r in rows:
        corrido += r.get("balance") or 0.0
        movs.append({
            "fecha": r.get("date"), "asiento": r.get("move_name"),
            "diario": r["journal_id"][1] if r.get("journal_id") else "",
            "cuenta": r["account_id"][1] if r.get("account_id") else "",
            "tercero": r["partner_id"][1] if r.get("partner_id") else "",
            "concepto": r.get("name") or "", "referencia": r.get("ref") or "",
            "cargo": _r(r.get("debit")), "abono": _r(r.get("credit")), "saldo": _r(corrido),
            "analitica": r.get("analytic_distribution") or None,
            "estado": r.get("parent_state"),
        })
    periodo = await saldos(kw, dom)
    cargos = sum(v["debe"] for v in periodo.values())
    abonos = sum(v["haber"] for v in periodo.values())
    final = inicial + cargos - abonos
    out = {"cuentas": [f"{plan[i]['codigo']} {plan[i]['nombre']}".strip() for i in ids[:30] if i in plan],
           "desde": d1.isoformat(), "hasta": d2.isoformat(), "saldo_inicial": _r(inicial), "cargos": _r(cargos),
           "abonos": _r(abonos), "saldo_final": _r(final), "movimientos_en_periodo": total, "movimientos": movs}
    if len(ids) > 30:
        out["cuentas"].append(f"... y {len(ids) - 30} cuentas más")
    if total > len(movs):
        out["aviso"] = (f"Se muestran {len(movs)} de {total} movimientos; el saldo de cada línea solo es correcto "
                        "para los mostrados. Acota fechas o sube 'limite' (máx. 1000). Saldo final y totales sí son completos.")
    return out


def _secciones(plan: dict[int, dict], sal: dict[int, dict], grupos: list[str], signo: int) -> tuple[list[dict], float]:
    secciones, total = [], 0.0
    for tipo in grupos:
        filas = []
        for acc_id, v in sal.items():
            if plan.get(acc_id, {}).get("tipo") != tipo or not _r(v["saldo"]):
                continue
            filas.append({"codigo": plan[acc_id]["codigo"], "cuenta": plan[acc_id]["nombre"], "importe": _r(signo * v["saldo"])})
        if filas:
            filas.sort(key=lambda f: f["codigo"])
            sub = sum(f["importe"] for f in filas)
            total += sub
            secciones.append({"grupo": TIPOS[tipo], "total": _r(sub), "cuentas": filas})
    return secciones, total


async def estado_resultados(kw: Kw, desde: str, hasta: str, compania: str = "", incluir_borradores: bool = False) -> dict:
    d1, d2 = _fecha(desde, "desde"), _fecha(hasta, "hasta")
    plan = await cuentas(kw)
    ids = [i for i, a in plan.items() if a["tipo"] in RESULTADOS]
    sal = await saldos(kw, base_domain(compania, incluir_borradores) + [
        ("account_id", "in", ids), ("date", ">=", d1.isoformat()), ("date", "<=", d2.isoformat())])
    ingresos, total_ingresos = _secciones(plan, sal, INGRESOS, -1)
    gastos, total_gastos = _secciones(plan, sal, COSTOS_GASTOS, 1)
    costo = next((s["total"] for s in gastos if s["grupo"] == TIPOS["expense_direct_cost"]), 0.0)
    ventas = next((s["total"] for s in ingresos if s["grupo"] == TIPOS["income"]), 0.0)
    return {"desde": d1.isoformat(), "hasta": d2.isoformat(), "compania": compania or "todas las permitidas",
            "ingresos": ingresos, "total_ingresos": _r(total_ingresos),
            "costos_y_gastos": gastos, "total_costos_y_gastos": _r(total_gastos),
            "utilidad_bruta": _r(ventas - costo), "utilidad_neta": _r(total_ingresos - total_gastos),
            "nota": "Ingresos en positivo; costos y gastos en positivo. Utilidad neta = ingresos - costos y gastos."}


async def balance_general(kw: Kw, uid: int, fecha: str, compania: str = "", incluir_borradores: bool = False) -> dict:
    corte = _fecha(fecha, "fecha")
    plan = await cuentas(kw)
    fy = await inicio_ejercicio(kw, uid, corte)
    base = base_domain(compania, incluir_borradores)
    hasta = await saldos(kw, base + [("date", "<=", corte.isoformat())])
    previo = await saldos(kw, base + [("date", "<", fy.isoformat())])
    activo, total_activo = _secciones(plan, hasta, ACTIVO, 1)
    pasivo, total_pasivo = _secciones(plan, hasta, PASIVO, -1)
    capital, total_capital = _secciones(plan, hasta, CAPITAL, -1)
    pl_total = sum(v["saldo"] for i, v in hasta.items() if plan.get(i, {}).get("tipo") in RESULTADOS)
    pl_previo = sum(v["saldo"] for i, v in previo.items() if plan.get(i, {}).get("tipo") in RESULTADOS)
    del_ejercicio, anteriores = -(pl_total - pl_previo), -pl_previo
    resultados = []
    if _r(anteriores):
        resultados.append({"codigo": "", "cuenta": "Resultados de ejercicios anteriores (no distribuidos)",
                           "importe": _r(anteriores)})
    if _r(del_ejercicio):
        resultados.append({"codigo": "", "cuenta": f"Resultado del ejercicio (desde {fy.isoformat()})",
                           "importe": _r(del_ejercicio)})
    if resultados:
        capital.append({"grupo": "Resultados no asignados", "total": _r(anteriores + del_ejercicio), "cuentas": resultados})
        total_capital += anteriores + del_ejercicio
    orden_ids = [i for i, v in hasta.items() if plan.get(i, {}).get("tipo") == "off_balance" and _r(v["saldo"])]
    out = {"fecha": corte.isoformat(), "inicio_ejercicio": fy.isoformat(), "compania": compania or "todas las permitidas",
           "activo": activo, "total_activo": _r(total_activo), "pasivo": pasivo, "total_pasivo": _r(total_pasivo),
           "capital": capital, "total_capital": _r(total_capital),
           "total_pasivo_y_capital": _r(total_pasivo + total_capital),
           "diferencia": _r(total_activo - total_pasivo - total_capital)}
    if orden_ids:
        out["cuentas_de_orden"] = [{"codigo": plan[i]["codigo"], "cuenta": plan[i]["nombre"], "saldo": _r(hasta[i]["saldo"])}
                                   for i in orden_ids]
    return out


TRAMOS = [("por_vencer", None, 0), ("1_30", 1, 30), ("31_60", 31, 60), ("61_90", 61, 90), ("mas_de_90", 91, None)]


async def antiguedad(kw: Kw, tipo: str = "cobrar", tercero: str = "", compania: str = "", limite: int = 50) -> dict:
    t = str(tipo).strip().lower()
    if t in ("cobrar", "clientes", "cxc", "receivable"):
        account_type, signo, nombre = "asset_receivable", 1, "Cuentas por cobrar"
    elif t in ("pagar", "proveedores", "cxp", "payable"):
        account_type, signo, nombre = "liability_payable", -1, "Cuentas por pagar"
    else:
        raise AccountingError("'tipo' debe ser 'cobrar' o 'pagar'")
    hoy = date.today()
    base = base_domain(compania) + [("account_id.account_type", "=", account_type), ("reconciled", "=", False),
                                    ("amount_residual", "!=", 0)]
    if tercero:
        base.append(("partner_id", "ilike", tercero))
    por_tercero: dict[Any, dict] = {}
    for clave, desde_dias, hasta_dias in TRAMOS:
        dom = list(base)
        if desde_dias is None:  # not yet due: maturity today or later, or no maturity date
            dom += ["|", ("date_maturity", ">=", hoy.isoformat()), ("date_maturity", "=", False)]
        else:
            dom.append(("date_maturity", "<=", (hoy - timedelta(days=desde_dias)).isoformat()))
            if hasta_dias is not None:
                dom.append(("date_maturity", ">=", (hoy - timedelta(days=hasta_dias)).isoformat()))
        rows = await kw("account.move.line", "read_group", [dom, ["amount_residual:sum"], ["partner_id"]], {"lazy": False})
        for row in rows:
            p = row.get("partner_id")
            key = p[0] if p else 0
            entry = por_tercero.setdefault(key, {"tercero": p[1] if p else "(sin tercero)", "tercero_id": key or None,
                                                 **{c: 0.0 for c, _, _ in TRAMOS}})
            entry[clave] += signo * (row.get("amount_residual") or 0.0)
    filas = []
    for e in por_tercero.values():
        for c, _, _ in TRAMOS:
            e[c] = _r(e[c])
        e["total"] = _r(sum(e[c] for c, _, _ in TRAMOS))
        if e["total"] or any(e[c] for c, _, _ in TRAMOS):
            filas.append(e)
    filas.sort(key=lambda e: -abs(e["total"]))
    totales = {c: _r(sum(e[c] for e in filas)) for c, _, _ in [*TRAMOS, ("total", 0, 0)]}
    return {"reporte": nombre, "al_dia": hoy.isoformat(), "compania": compania or "todas las permitidas",
            "nota": "Saldo pendiente actual por fecha de vencimiento (días vencidos al día de hoy).",
            "terceros_con_saldo": len(filas), "terceros": filas[: max(1, min(int(limite), 500))], "totales": totales}


async def saldo_agrupado(kw: Kw, modelo: str, dominio: list, cuenta: str = "", desde: str = "", hasta: str = "",
                         compania: str = "", incluir_borradores: bool = False, campos: list[str] | None = None,
                         agrupar_por: list[str] | None = None, limite: int = 500) -> dict:
    """One read_group call (plus one for the opening balance when `desde` is given)."""
    groupby = list(agrupar_por or ["company_id"])
    fields = [f if ":" in f else f"{f}:sum" for f in (campos or ["debit:sum", "credit:sum", "balance:sum"])]
    domain = list(dominio)
    if modelo == "account.move.line":
        domain += base_domain(compania, incluir_borradores)
        if cuenta:
            domain.append(("account_id", "in", filtrar_cuentas(await cuentas(kw), cuenta)))
    elif compania:
        domain.append(("company_id", "ilike", compania))
    d1 = _fecha(desde, "desde") if desde else None
    d2 = _fecha(hasta, "hasta") if hasta else None
    periodo = list(domain)
    if d1:
        periodo.append(("date", ">=", d1.isoformat()))
    if d2:
        periodo.append(("date", "<=", d2.isoformat()))

    def key(row: dict) -> tuple:
        return tuple(tuple(row[g]) if isinstance(row.get(g), list) else row.get(g) for g in groupby)

    async def grupos(dom: list) -> list[dict]:
        rows = await kw(modelo, "read_group", [dom, fields, groupby], {"lazy": False, "limit": max(1, min(int(limite), 2000))})
        return [{k: (_r(v) if isinstance(v, float) else v) for k, v in r.items() if k != "__domain"} for r in rows]

    filas = await grupos(periodo)
    out: dict = {"modelo": modelo, "agrupado_por": groupby, "desde": d1.isoformat() if d1 else "(inicio)",
                 "hasta": d2.isoformat() if d2 else "(hoy)", "grupos": filas}
    # Opening balance per group, so "saldo_final" is the accumulated balance at `hasta`.
    if modelo == "account.move.line" and d1 and "balance:sum" in fields:
        previos = {key(r): r.get("balance", 0.0) for r in await grupos(domain + [("date", "<", d1.isoformat())])}
        vistos = set()
        for r in filas:
            k = key(r)
            vistos.add(k)
            r["saldo_inicial"] = _r(previos.get(k, 0.0))
            r["saldo_final"] = _r(r["saldo_inicial"] + (r.get("balance") or 0.0))
        for k, saldo in previos.items():  # groups with an opening balance but no movements in the period
            if k not in vistos and _r(saldo):
                filas.append({**{g: (list(v) if isinstance(v, tuple) else v) for g, v in zip(groupby, k)},
                              "__count": 0, "saldo_inicial": _r(saldo), "saldo_final": _r(saldo)})
        out["nota"] = ("debit/credit/balance = movimientos del periodo; saldo_final = saldo acumulado a 'hasta' "
                       "(incluye todo el historial; para cuentas de resultados usa balanza_comprobacion).")
    numeric = [f.split(":")[0] for f in fields] + (["saldo_inicial", "saldo_final"] if "nota" in out else [])
    out["totales"] = {f: _r(sum((r.get(f) or 0.0) for r in filas if isinstance(r.get(f, 0.0), (int, float))))
                      for f in numeric}
    return out
