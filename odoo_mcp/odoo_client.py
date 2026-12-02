"""Minimal client for Odoo 18's external JSON-RPC API (/jsonrpc).

Every call uses the end user's own credentials (login + password or API key),
so Odoo applies that user's access rights and record rules.
"""

from __future__ import annotations

import itertools
from typing import Any

import httpx


class OdooError(Exception):
    pass


_ids = itertools.count(1)


class OdooClient:
    def __init__(self, base_url: str, db: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.db = db
        self._http = httpx.AsyncClient(timeout=timeout)

    async def _call(self, service: str, method: str, *args: Any) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "method": "call",
            "params": {"service": service, "method": method, "args": list(args)},
            "id": next(_ids),
        }
        resp = await self._http.post(f"{self.base_url}/jsonrpc", json=payload)
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            err = data["error"]
            msg = (err.get("data") or {}).get("message") or err.get("message") or str(err)
            raise OdooError(msg)
        return data.get("result")

    async def authenticate(self, login: str, api_key: str) -> int | None:
        """Return the uid when the credentials are valid, otherwise None."""
        uid = await self._call("common", "authenticate", self.db, login, api_key, {})
        return uid or None

    async def execute_kw(
        self,
        uid: int,
        api_key: str,
        model: str,
        method: str,
        args: list | None = None,
        kwargs: dict | None = None,
    ) -> Any:
        return await self._call(
            "object", "execute_kw", self.db, uid, api_key, model, method, args or [], kwargs or {}
        )

    async def aclose(self) -> None:
        await self._http.aclose()
