"""A thin client for Odoo's external XML-RPC API."""

from __future__ import annotations

import xmlrpc.client
from typing import Any

from .services import ODOO_URL, passwords

LOGINS = {"admin": "admin", "agent": "agent@brightleaf.example"}


class Client:
    """One authenticated user on one database."""

    def __init__(self, database: str, user: str = "admin") -> None:
        self.database = database
        self._password = passwords()[user]
        common = xmlrpc.client.ServerProxy(f"{ODOO_URL}/xmlrpc/2/common", allow_none=True)
        self.uid = common.authenticate(database, LOGINS[user], self._password, {})
        if not self.uid:
            raise PermissionError(f"Odoo rejected the {user} login on {database}")
        self._models = xmlrpc.client.ServerProxy(f"{ODOO_URL}/xmlrpc/2/object", allow_none=True)

    def call(self, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
        return self._models.execute_kw(
            self.database, self.uid, self._password, model, method, list(args), kwargs
        )

    def search_read(self, model: str, domain: list, fields: list[str], **kwargs: Any) -> list[dict]:
        return self.call(model, "search_read", domain, fields=fields, **kwargs)

    def one(self, model: str, domain: list, fields: list[str]) -> dict | None:
        rows = self.search_read(model, domain, fields, limit=1)
        return rows[0] if rows else None
