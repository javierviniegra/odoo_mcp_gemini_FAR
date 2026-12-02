"""Minimal, database-free OAuth 2.0 authorization server.

Flow (Authorization Code, optional PKCE S256):

1. Gemini opens  GET /authorize?client_id=...&redirect_uri=...&state=...&scope=...
2. The user sees a form and types their Odoo login and password or API key.
3. The credentials are checked against Odoo (common.authenticate). On success the
   browser is redirected to redirect_uri?code=...&state=...
4. Gemini calls POST /token (client_id + client_secret) and gets
   access_token + refresh_token.
5. Gemini sends "Authorization: Bearer <access_token>" on every /mcp call.

Codes and tokens are Fernet blobs (AES + HMAC) holding the user's uid, login and
Odoo secret. Nothing is stored server-side, so restarts and updates keep every
session. Rotating TOKEN_SECRET invalidates every issued token.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import Settings
from .odoo_client import OdooClient, OdooError

SCOPES = ["odoo"]
CODE_TTL = 300


class TokenCodec:
    def __init__(self, secret: str):
        self._f = Fernet(secret.encode() if isinstance(secret, str) else secret)
        self._used_codes: dict[str, float] = {}

    def encode(self, typ: str, ttl: int, **claims: Any) -> str:
        body = {"typ": typ, "exp": int(time.time()) + ttl, "jti": secrets.token_urlsafe(8), **claims}
        return self._f.encrypt(json.dumps(body).encode()).decode()

    def decode(self, token: str, typ: str) -> dict | None:
        try:
            body = json.loads(self._f.decrypt(token.encode()))
        except (InvalidToken, ValueError):
            return None
        if body.get("typ") != typ or body.get("exp", 0) < time.time():
            return None
        return body

    def consume_code(self, jti: str) -> bool:
        """Refuse a code that was already exchanged (in-memory, best effort)."""
        now = time.time()
        for k, exp in list(self._used_codes.items()):
            if exp < now:
                del self._used_codes[k]
        if jti in self._used_codes:
            return False
        self._used_codes[jti] = now + CODE_TTL
        return True


def _oauth_error(error: str, desc: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": desc},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


LOGIN_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Conectar Odoo con Gemini</title>
<style>
 body{{font-family:system-ui,sans-serif;background:#f4f4f7;margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}}
 form{{background:#fff;padding:28px;border-radius:12px;max-width:380px;width:100%;box-shadow:0 2px 12px #0002}}
 h1{{font-size:20px;margin:0 0 6px}} p{{color:#555;font-size:14px}}
 label{{display:block;font-size:14px;margin:14px 0 4px}}
 input{{width:100%;box-sizing:border-box;padding:10px;border:1px solid #ccc;border-radius:8px;font-size:15px}}
 button{{margin-top:20px;width:100%;padding:11px;border:0;border-radius:8px;background:#714B67;color:#fff;font-size:15px;cursor:pointer}}
 .err{{color:#b00020;font-size:14px}}
</style></head><body>
<form method="post" action="authorize">
 <h1>Conectar Odoo con Gemini</h1>
 <p>Base de datos: <b>{db}</b>. Gemini actuará con tus permisos de Odoo.</p>
 {error}
 <label for="login">Usuario de Odoo (correo)</label>
 <input id="login" name="login" type="text" autocomplete="username" required value="{login}">
 <label for="api_key">Contraseña de Odoo o API key</label>
 <input id="api_key" name="api_key" type="password" autocomplete="current-password" required>
 <p style="font-size:12px">Puedes usar tu contraseña normal de Odoo. Si tienes verificación en dos pasos o entras con Google, usa una API key: tu avatar &rarr; Mis preferencias &rarr; Seguridad de la cuenta &rarr; Nueva API key.</p>
 {hidden}
 <button type="submit">Autorizar</button>
</form></body></html>"""

_PASS_THROUGH = ("client_id", "redirect_uri", "state", "scope", "code_challenge", "code_challenge_method")


class OAuthServer:
    def __init__(self, settings: Settings, odoo: OdooClient):
        self.s = settings
        self.odoo = odoo
        self.codec = TokenCodec(settings.token_secret)

    # ---------- metadatos (RFC 8414) ----------
    async def metadata(self, request: Request) -> Response:
        base = self.s.public_base_url
        return JSONResponse(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"],
                "scopes_supported": SCOPES + ["offline_access"],
            }
        )

    # ---------- /authorize ----------
    def _check_client(self, params: dict) -> str | None:
        if params.get("client_id") != self.s.oauth_client_id:
            return "client_id desconocido"
        if params.get("redirect_uri") not in self.s.redirect_uris:
            return "redirect_uri no permitido"
        if params.get("response_type", "code") != "code":
            return "response_type debe ser code"
        if params.get("code_challenge") and params.get("code_challenge_method", "plain") != "S256":
            return "solo se admite code_challenge_method=S256"
        return None

    def _render(self, params: dict, error: str = "", login: str = "") -> HTMLResponse:
        hidden = "".join(
            f'<input type="hidden" name="{k}" value="{html.escape(params.get(k, ""))}">'
            for k in _PASS_THROUGH
        )
        body = LOGIN_PAGE.format(
            db=html.escape(self.s.odoo_db),
            error=f'<p class="err">{html.escape(error)}</p>' if error else "",
            login=html.escape(login),
            hidden=hidden,
        )
        return HTMLResponse(
            body,
            headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"},
        )

    async def authorize(self, request: Request) -> Response:
        if request.method == "GET":
            params = dict(request.query_params)
            problem = self._check_client(params)
            if problem:
                # Never redirect to an unvalidated redirect_uri
                return HTMLResponse(f"<h1>Solicitud inválida</h1><p>{html.escape(problem)}</p>", 400)
            return self._render(params)

        form = await request.form()
        params = {k: str(form.get(k, "")) for k in _PASS_THROUGH}
        problem = self._check_client(params)
        if problem:
            return HTMLResponse(f"<h1>Solicitud inválida</h1><p>{html.escape(problem)}</p>", 400)

        login = str(form.get("login", "")).strip()
        api_key = str(form.get("api_key", "")).strip()
        try:
            uid = await self.odoo.authenticate(login, api_key)
        except (OdooError, Exception):  # noqa: BLE001 - show a generic error
            uid = None
        if not uid:
            return self._render(params, "Usuario, contraseña o API key incorrectos.", login)

        code = self.codec.encode(
            "code",
            CODE_TTL,
            uid=uid,
            login=login,
            key=api_key,
            client_id=params["client_id"],
            redirect_uri=params["redirect_uri"],
            scope=params.get("scope") or "odoo",
            cc=params.get("code_challenge") or None,
        )
        query = {"code": code}
        if params.get("state"):
            query["state"] = params["state"]
        return RedirectResponse(f"{params['redirect_uri']}?{urlencode(query)}", status_code=302)

    # ---------- /token ----------
    def _client_credentials(self, request: Request, form: Any) -> tuple[str, str]:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                cid, _, csec = base64.b64decode(auth[6:]).decode().partition(":")
                from urllib.parse import unquote

                return unquote(cid), unquote(csec)
            except Exception:  # noqa: BLE001
                return "", ""
        return str(form.get("client_id", "")), str(form.get("client_secret", ""))

    def _issue(self, uid: int, login: str, key: str, scope: str) -> JSONResponse:
        common = {"uid": uid, "login": login, "key": key, "scope": scope}
        return JSONResponse(
            {
                "access_token": self.codec.encode("access", self.s.access_token_ttl, **common),
                "token_type": "Bearer",
                "expires_in": self.s.access_token_ttl,
                "refresh_token": self.codec.encode("refresh", self.s.refresh_token_ttl, **common),
                "scope": scope,
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    async def token(self, request: Request) -> Response:
        form = await request.form()
        cid, csec = self._client_credentials(request, form)
        if not (
            secrets.compare_digest(cid, self.s.oauth_client_id)
            and secrets.compare_digest(csec, self.s.oauth_client_secret)
        ):
            return _oauth_error("invalid_client", "Credenciales de cliente inválidas", 401)

        grant = form.get("grant_type")
        if grant == "authorization_code":
            body = self.codec.decode(str(form.get("code", "")), "code")
            if not body or body["client_id"] != cid:
                return _oauth_error("invalid_grant", "Código inválido o expirado")
            if form.get("redirect_uri") and form.get("redirect_uri") != body["redirect_uri"]:
                return _oauth_error("invalid_grant", "redirect_uri no coincide")
            if body.get("cc"):
                verifier = str(form.get("code_verifier", ""))
                digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                if not secrets.compare_digest(digest, body["cc"]):
                    return _oauth_error("invalid_grant", "code_verifier incorrecto")
            if not self.codec.consume_code(body["jti"]):
                return _oauth_error("invalid_grant", "Código ya utilizado")
            return self._issue(body["uid"], body["login"], body["key"], body["scope"])

        if grant == "refresh_token":
            body = self.codec.decode(str(form.get("refresh_token", "")), "refresh")
            if not body:
                return _oauth_error("invalid_grant", "refresh_token inválido o expirado")
            # Re-check against Odoo: a revoked API key or changed password ends access
            try:
                uid = await self.odoo.authenticate(body["login"], body["key"])
            except Exception:  # noqa: BLE001
                uid = None
            if not uid:
                return _oauth_error("invalid_grant", "La API key de Odoo ya no es válida")
            return self._issue(uid, body["login"], body["key"], body["scope"])

        return _oauth_error("unsupported_grant_type", f"grant_type no soportado: {grant}")
