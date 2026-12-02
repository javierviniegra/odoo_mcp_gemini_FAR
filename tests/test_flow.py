"""End-to-end test against a fake Odoo: full OAuth flow, MCP calls and validated writes.

Run from the project folder:  python -m tests.test_flow
(TEST_PREFIX=/odoo_mcp simulates running behind a path-prefix reverse proxy.)
Prints "TODO OK" when everything passes; the daily update relies on that line.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import threading
import time
from urllib.parse import parse_qs, urlparse

import httpx
import uvicorn
from cryptography.fernet import Fernet
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

FAKE_PORT, MCP_PORT = 18069, 18080
# Simula Apache "ProxyPass /odoo_mcp/ http://127.0.0.1:8050/" con TEST_PREFIX=/odoo_mcp
PREFIX = os.environ.get("TEST_PREFIX", "").rstrip("/")


def strip_prefix(app):
    """Imita al reverse proxy: quita el prefijo; lo demás (/.well-known/...) pasa igual."""
    async def wrapped(scope, receive, send):
        if PREFIX and scope["type"] == "http" and scope["path"].startswith(PREFIX + "/"):
            scope = dict(scope, path=scope["path"][len(PREFIX):], raw_path=None)
        await app(scope, receive, send)
    return wrapped
REDIRECT = "https://vertexaisearch.cloud.google.com/oauth-redirect"


FIELDS = {
    "project.task": {
        "name": {"type": "char", "string": "Title"},
        "project_id": {"type": "many2one", "relation": "project.project", "string": "Project"},
        "stage_id": {"type": "many2one", "relation": "project.task.type", "string": "Stage"},
        "date_deadline": {"type": "datetime", "string": "Deadline"},
        "user_ids": {"type": "many2many", "relation": "res.users", "string": "Assignees"},
        "priority": {"type": "selection", "selection": [["0", "Low"], ["1", "High"]], "string": "Priority"},
        "tag_ids": {"type": "many2many", "relation": "project.tags", "string": "Tags"},
        "company_id": {"type": "many2one", "relation": "res.company", "string": "Company"},
        "child_ids": {"type": "one2many", "relation": "project.task", "string": "Sub-tasks"},
        "is_closed": {"type": "boolean", "readonly": True, "string": "Closing Stage"},
    }
}
DB: dict = {}


def reset_db():
    DB.clear()
    DB.update({
        "res.users": {7: {"name": "Ana"}, 8: {"name": "Luis Pérez"}},
        "project.project": {1: {"name": "Aperturas"}, 2: {"name": "Mantenimiento"}},
        "project.task.type": {10: {"name": "Por hacer", "project_ids": [1]}, 11: {"name": "En progreso", "project_ids": [1]},
                              12: {"name": "En progreso", "project_ids": [2]}},
        "project.tags": {20: {"name": "Urgente"}},
        "project.task": {100: {"name": "Instalar cocina", "project_id": 1, "stage_id": 10, "user_ids": [7],
                               "date_deadline": False, "priority": "0", "tag_ids": []}},
    })
    WRITES.clear()


WRITES: list = []


def _out(model, rid, fields):
    rec = DB[model][rid]
    row = {"id": rid, "display_name": rec.get("name")}
    for f in fields or rec:
        meta = FIELDS.get(model, {}).get(f, {})
        v = rec.get(f, False)
        if meta.get("type") == "many2one" and v:
            v = [v, DB[meta["relation"]][v]["name"]]
        row[f] = v
    return row


def _apply(model, rid, vals):
    rec = DB[model][rid]
    for f, v in vals.items():
        if FIELDS[model][f]["type"] == "many2many":
            cur = list(rec.get(f, []))
            for cmd in v:
                if cmd[0] == 6:
                    cur = list(cmd[2])
                elif cmd[0] == 4 and cmd[1] not in cur:
                    cur.append(cmd[1])
                elif cmd[0] == 3:
                    cur = [x for x in cur if x != cmd[1]]
            rec[f] = cur
        else:
            rec[f] = v


def odoo_call(model, method, args, kwargs):
    if method == "fields_get":
        wanted = args[0] if args else None
        meta = FIELDS.get(model, {})
        return {k: v for k, v in meta.items() if not wanted or k in wanted}
    if method == "name_search":
        name, domain = args[0], args[1]
        rows = [(i, r["name"]) for i, r in DB.get(model, {}).items() if name.lower() in r["name"].lower()]
        for leaf in domain:
            if leaf[0] == "project_ids":
                rows = [(i, n) for i, n in rows if set(DB[model][i]["project_ids"]) & set(leaf[2])]
        return [list(r) for r in rows[: args[3]]]
    if model in DB and method == "read":
        return [_out(model, i, kwargs.get("fields")) for i in args[0] if i in DB[model]]
    if model in DB and method == "write":
        WRITES.append((model, args[0], args[1]))
        for i in args[0]:
            _apply(model, i, args[1])
        return True
    if model == "project.task" and method == "search_read":
        name = next((leaf[2] for leaf in args[0] if leaf[0] == "name"), "")
        return [_out(model, i, kwargs.get("fields")) for i, r in DB[model].items() if name.lower() in r["name"].lower()]
    if model == "res.users" and method == "read":
        return [{"id": 7, "name": "Ana"}]
    return {"search_read": [{"id": 1, "name": f"{model} demo", "args": args}], "read": [{"id": 7, "name": "Ana"}],
            "search_count": 3, "create": 42, "search": [5]}.get(method, True)


async def fake_jsonrpc(request: Request):
    p = (await request.json())["params"]
    if p["service"] == "common":
        _db, login, key, _ = p["args"]
        return JSONResponse({"jsonrpc": "2.0", "id": 1, "result": 7 if (login, key) == ("ana@x.com", "KEY") else False})
    _db, uid, key, model, method, args, kwargs = p["args"]
    assert uid == 7 and key == "KEY"
    return JSONResponse({"jsonrpc": "2.0", "id": 1, "result": odoo_call(model, method, args, kwargs)})


def serve(app, port):
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            httpx.get(f"http://127.0.0.1:{port}/healthz")
            return
        except httpx.HTTPError:
            time.sleep(0.1)


async def main():
    os.environ.update(
        ODOO_URL=f"http://127.0.0.1:{FAKE_PORT}", ODOO_DB="demo", PUBLIC_BASE_URL=f"http://127.0.0.1:{MCP_PORT}{PREFIX}",
        OAUTH_CLIENT_ID="gemini", OAUTH_CLIENT_SECRET="s3cret", TOKEN_SECRET=Fernet.generate_key().decode(),
    )
    serve(Starlette(routes=[Route("/jsonrpc", fake_jsonrpc, methods=["POST"]),
                            Route("/healthz", lambda r: JSONResponse({}))]), FAKE_PORT)
    from odoo_mcp.server import app
    serve(strip_prefix(app), MCP_PORT)
    base = f"http://127.0.0.1:{MCP_PORT}{PREFIX}"

    async with httpx.AsyncClient(base_url=base) as c:
        r = await c.post("/mcp", json={})
        assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"], r.text
        print("1. /mcp sin token -> 401 con WWW-Authenticate  [OK]")
        meta = (await c.get("/.well-known/oauth-authorization-server")).json()
        assert meta["token_endpoint"].endswith("/token")
        prm = await c.get(f"http://127.0.0.1:{MCP_PORT}/.well-known/oauth-protected-resource{PREFIX}/mcp")
        assert prm.status_code == 200, prm.text
        print("2. metadatos OAuth y protected resource  [OK]")

        verifier = secrets.token_urlsafe(40)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        q = dict(client_id="gemini", redirect_uri=REDIRECT, response_type="code", state="xyz", scope="odoo",
                 code_challenge=challenge, code_challenge_method="S256")
        assert (await c.get("/authorize", params={**q, "redirect_uri": "https://evil.com"})).status_code == 400
        r = await c.get("/authorize", params=q)
        assert r.status_code == 200 and "API key" in r.text and 'action="authorize"' in r.text
        bad = await c.post("/authorize", data={**q, "login": "ana@x.com", "api_key": "MAL"})
        assert "incorrectos" in bad.text
        r = await c.post("/authorize", data={**q, "login": "ana@x.com", "api_key": "KEY"})
        assert r.status_code == 302, r.text
        loc = urlparse(r.headers["location"])
        qs = parse_qs(loc.query)
        assert qs["state"] == ["xyz"]
        code = qs["code"][0]
        print("3. /authorize: valida redirect_uri, rechaza credenciales malas, emite code  [OK]")

        tok = await c.post("/token", data=dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT,
                                               code_verifier=verifier), auth=("gemini", "s3cret"))
        assert tok.status_code == 200, tok.text
        tokens = tok.json()
        again = await c.post("/token", data=dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT,
                                                 code_verifier=verifier, client_id="gemini", client_secret="s3cret"))
        assert again.status_code == 400
        ref = await c.post("/token", data=dict(grant_type="refresh_token", refresh_token=tokens["refresh_token"],
                                               client_id="gemini", client_secret="s3cret"))
        assert ref.status_code == 200
        print("4. /token: canje con PKCE, bloqueo de reuso, refresh  [OK]")

    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    async with streamablehttp_client(f"{base}/mcp", headers=headers) as (read, write, _):
        async with ClientSession(read, write) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            print("5. herramientas:", tools)
            who = await s.call_tool("quien_soy", {})
            assert "Ana" in who.content[0].text, who
            res = await s.call_tool("buscar_registros", {"modelo": "crm.lead", "dominio": '[["id",">",0]]'})
            assert not res.isError and "crm.lead demo" in res.content[0].text, res
            bad = await s.call_tool("buscar_registros", {"modelo": "hr.payslip"})
            assert bad.isError
            created = await s.call_tool("crear_oportunidad", {"titulo": "Prueba", "cliente": "ACME"})
            assert '"id": 42' in created.content[0].text or "42" in created.content[0].text
            print("6. llamadas MCP con credenciales de Odoo por usuario  [OK]")

            reset_db()
            r = await s.call_tool("modificar_tarea", {
                "tarea": "Instalar cocina", "etapa": "En progreso", "fecha_limite": "2026-12-31",
                "responsables": ["Luis"], "prioridad": "alta", "agregar_etiquetas": ["Urgente"]})
            assert not r.isError, r.content[0].text
            t = DB["project.task"][100]
            assert t["stage_id"] == 11, t  # the stage of the task's own project, not project 2's
            assert t["date_deadline"] == "2026-12-31 12:00:00" and t["user_ids"] == [8], t
            assert t["priority"] == "1" and t["tag_ids"] == [20], t
            body = json.loads(r.content[0].text)
            assert body["cambios"]["stage_id"] == {"antes": "Por hacer", "despues": "En progreso"}, body
            print("7. modificar_tarea: etapa del proyecto correcto, fecha, responsables, prioridad, etiquetas  [OK]")

            r = await s.call_tool("actualizar_registro", {"modelo": "project.task", "registro_id": 100,
                                                          "valores": '{"user_ids": {"agregar": ["Ana"]}, "name": "Cocina"}'})
            assert not r.isError and DB["project.task"][100]["user_ids"] == [8, 7], r.content[0].text
            for valores, expected in [
                ('{"company_id": 2}', "protected"),
                ('{"is_closed": true}', "read-only"),
                ('{"child_ids": [1]}', "cannot be changed"),
                ('{"campo_x": 1}', "does not exist"),
                ('{"stage_id": "Terminado"}', "No project.task.type"),
                ('{"priority": "9"}', "Invalid value"),
                ('{"date_deadline": "31/12/2026"}', "YYYY-MM-DD"),
                ("no es json", "JSON"),
            ]:
                before = len(WRITES)
                r = await s.call_tool("actualizar_registro", {"modelo": "project.task", "registro_id": 100, "valores": valores})
                assert r.isError and expected in r.content[0].text, (valores, r.content[0].text)
                assert len(WRITES) == before, "a refused change must not reach Odoo"
            r = await s.call_tool("actualizar_registro", {"modelo": "account.move", "registro_id": 1, "valores": '{"ref": "x"}'})
            assert r.isError and "cannot be modified" in r.content[0].text
            print("8. actualizar_registro: valida campos, bloquea protegidos/solo lectura/one2many/modelos no permitidos  [OK]")
    print("\nTODO OK")


if __name__ == "__main__":
    asyncio.run(main())
