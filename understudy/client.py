"""A thin client for Odoo's external JSON-RPC API.

JSON-RPC rather than XML-RPC: Odoo's XML-RPC endpoint reports an error when a method returns
nothing, even though the method ran and was saved.
"""

from __future__ import annotations

import http.client
import json
from typing import Any

from .services import ODOO_PORT, passwords

LOGINS = {"admin": "admin", "agent": "agent@brightleaf.example"}


class OdooError(Exception):
    """Odoo refused a request. The message is safe to show to an agent."""


class Client:
    """One authenticated user on one database."""

    def __init__(self, database: str, user: str = "admin") -> None:
        self.database = database
        self._password = passwords()[user]
        self._http = http.client.HTTPConnection("127.0.0.1", ODOO_PORT, timeout=60)
        self.uid = self._request("common", "authenticate", database, LOGINS[user],
                                 self._password, {})
        if not self.uid:
            raise PermissionError(f"Odoo rejected the {user} login on {database}")

    def _request(self, service: str, method: str, *args: Any) -> Any:
        body = json.dumps({"jsonrpc": "2.0", "method": "call", "id": 1,
                           "params": {"service": service, "method": method, "args": args}})
        try:
            self._http.request("POST", "/jsonrpc", body, {"Content-Type": "application/json"})
            answer = json.loads(self._http.getresponse().read())
        except (OSError, http.client.HTTPException):
            # Never retry here: the request may already have changed records.
            self._http.close()
            raise
        if "error" in answer:
            data = answer["error"].get("data") or {}
            raise OdooError(data.get("message") or answer["error"]["message"])
        return answer.get("result")

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        return self._request("object", "execute_kw", self.database, self.uid, self._password,
                             model, method, list(args), kwargs)

    def search_read(self, model: str, domain: list, fields: list[str], **kwargs: Any) -> list[dict]:
        return self.call(model, "search_read", domain, fields=fields, **kwargs)

    def one(self, model: str, domain: list, fields: list[str]) -> dict | None:
        rows = self.search_read(model, domain, fields, limit=1)
        return rows[0] if rows else None
