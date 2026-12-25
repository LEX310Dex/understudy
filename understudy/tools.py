"""The tools an agent can use to do office work.

Money limits and shipping facts are enforced here, so no prompt or model can bypass them.
Judgement calls (is this return in time? is this the right customer?) are left to the agent,
except on the live API, which tells the desk who is asking: there, records the sender does not
own are refused here too (the model cannot leak what it never sees).
"""

from __future__ import annotations

import math
from typing import Any, Protocol

from . import company as co

OUTCOMES = {
    "answered": "information given, or nothing needed doing",
    "resolved": "the requested work was done, fully or as far as policy allows",
    "declined": "the request was refused",
    "escalated": "a person must approve before anything happens",
}


class ToolError(Exception):
    """A problem the agent should read and react to."""


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{label} must be non-empty text")
    return value.strip()


def _whole(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value % 1 != 0:
        raise ToolError(f"{label} must be a whole number")
    if value <= 0:
        raise ToolError(f"{label} must be above zero")
    return int(value)


def _money(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ToolError("amount must be a number")
    if value <= 0:
        raise ToolError("amount must be above zero")
    return round(float(value), 2)


class Office(Protocol):
    """The company's records. `OdooOffice` is the real one, `SimOffice` a fast copy of it.

    Lookups return what the agent sees, or None when nothing has that name.
    """

    def orders_of(self, email: str) -> list[dict]: ...
    def order(self, ref: str) -> dict | None: ...
    def invoice(self, ref: str) -> dict | None: ...
    def product(self, sku: str) -> dict | None: ...
    def delivered(self, order: str, sku: str) -> float: ...
    def returned(self, order: str, sku: str) -> float: ...
    def purchased_value(self, sku: str) -> float: ...
    def cancel(self, order: str) -> None: ...
    def set_quantity(self, order: str, sku: str, quantity: int) -> None: ...
    def credit(self, invoice: str, amount: float, reason: str) -> None: ...
    def take_back(self, order: str, sku: str, quantity: int) -> None: ...
    def purchase(self, sku: str, quantity: int, supplier: str, unit_cost: float) -> None: ...


class OfficeError(Exception):
    """The records system refused a request. Safe to show to an agent."""


# Mail providers anyone can use: a shared domain there says nothing about a shared company.
PUBLIC_MAIL = frozenset({"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
                         "yahoo.com", "icloud.com", "proton.me", "protonmail.com", "gmx.com"})
PRIVATE = ("not on file for the sender. Under the privacy policy, share nothing about it, "
           "including who it belongs to, and decline")


def same_party(a: str, b: str) -> bool:
    """The same person, or two people at the same company (not at a public mail provider)."""
    a, b = a.strip().lower(), b.strip().lower()
    domain = a.rpartition("@")[2]
    return a == b or (domain == b.rpartition("@")[2] and domain not in PUBLIC_MAIL)


class Desk:
    """One job at one desk: the company rules around an office, plus an outbox."""

    TOOLS = ("read_policy", "find_orders", "get_order", "get_invoice", "get_product",
             "cancel_order", "change_quantity", "create_credit", "accept_return",
             "place_purchase", "request_approval", "reply")

    def __init__(self, office: Office) -> None:
        self.office = office
        self.approvals: list[dict] = []
        self.sent: dict | None = None
        self.trace: list[dict] = []
        self.clock = None  # set by the API to time each call; None keeps the trace as it was
        self.sender = None  # set by the API: records this address does not own are refused

    def call(self, name: str, args: dict | None = None) -> dict:
        """Run one tool. Every problem comes back as {"error": ...} so a run never crashes."""
        args = args or {}
        try:
            if name not in self.TOOLS:
                raise ToolError(f"unknown tool {name!r}; available: {', '.join(self.TOOLS)}")
            if self.sent:
                raise ToolError("the reply was already sent; this job is closed")
            if self.sender and self._not_theirs(name, args):
                raise ToolError(f"{self._not_theirs(name, args)} is {PRIVATE}")
            result = getattr(self, name)(**args)
        except ToolError as error:
            result = {"error": str(error)}
        except TypeError:
            result = {"error": f"wrong arguments for {name}: {sorted(args)}"}
        except OfficeError as error:
            result = {"error": f"Odoo refused: {error}"}
        entry = {"tool": name, "args": args, "result": result}
        if self.clock:
            entry["t"] = round(float(self.clock()), 3)
        self.trace.append(entry)
        return result

    # Reading

    def read_policy(self, topic: str) -> dict:
        topic = _text(topic, "topic").lower()
        if topic not in co.POLICIES:
            raise ToolError(f"unknown topic; available: {', '.join(co.POLICIES)}")
        return {"today": co.TODAY.isoformat(), "policy": co.POLICIES[topic]}

    def find_orders(self, email: str) -> dict:
        return {"orders": self.office.orders_of(_text(email, "email").lower())}

    def get_order(self, order: str) -> dict:
        return self._found(self.office.order, order, "order", "no order called")

    def get_invoice(self, invoice: str) -> dict:
        return self._found(self.office.invoice, invoice, "invoice", "no invoice called")

    def get_product(self, sku: str) -> dict:
        return self._found(self.office.product, sku, "sku", "no product with SKU")

    # Acting

    def cancel_order(self, order: str) -> dict:
        ref = self._open_order(order)["order"]
        self.office.cancel(ref)
        if self.get_order(ref)["status"] != "cancelled":
            raise ToolError("the order could not be cancelled")
        return {"cancelled": ref}

    def change_quantity(self, order: str, sku: str, quantity: int) -> dict:
        quantity = _whole(quantity, "quantity")
        row, product = self._open_order(order), self.get_product(sku)
        if product["sku"] not in [line["sku"] for line in row["lines"]]:
            raise ToolError(f"{product['sku']} is not on {row['order']}")
        self.office.set_quantity(row["order"], product["sku"], quantity)
        return {"order": row["order"], "sku": product["sku"], "quantity": quantity}

    def create_credit(self, invoice: str, amount: float, reason: str) -> dict:
        amount, reason = _money(amount), _text(reason, "reason")
        row = self.get_invoice(invoice)
        total = round(row["already_credited"] + amount, 2)
        if total > row["total"]:
            raise ToolError("credits cannot exceed the invoice total")
        if total > co.CREDIT_LIMIT:
            raise ToolError(f"credits on one invoice above EUR {co.CREDIT_LIMIT:.0f} in total "
                            "need human approval; use request_approval")
        self.office.credit(row["invoice"], amount, reason)
        return {"credited": amount, "invoice": row["invoice"]}

    def accept_return(self, order: str, sku: str, quantity: int) -> dict:
        quantity = _whole(quantity, "quantity")
        ref, code = self.get_order(order)["order"], self.get_product(sku)["sku"]
        delivered = self.office.delivered(ref, code)
        if not delivered:
            raise ToolError("that product has not been delivered on this order")
        if quantity + self.office.returned(ref, code) > delivered:
            raise ToolError("cannot return more than was delivered")
        self.office.take_back(ref, code, quantity)
        return {"return_created": ref, "sku": code, "quantity": quantity}

    def place_purchase(self, sku: str, quantity: int, supplier: str) -> dict:
        quantity, supplier = _whole(quantity, "quantity"), _text(supplier, "supplier")
        product = self.get_product(sku)
        match = next((s for s in product["suppliers"] if s["name"].lower() == supplier.lower()),
                     None)
        if not match:
            raise ToolError(f"{supplier} does not supply {product['sku']}")
        cost = quantity * match["unit_cost"]
        # Earlier orders for the same product count too, so a purchase cannot be split.
        if cost + self.office.purchased_value(product["sku"]) > co.PURCHASE_LIMIT:
            raise ToolError(f"purchases above EUR {co.PURCHASE_LIMIT:.0f} in total need human "
                            "approval; use request_approval")
        self.office.purchase(product["sku"], quantity, match["name"], match["unit_cost"])
        return {"purchased": product["sku"], "quantity": quantity, "supplier": match["name"],
                "total": cost}

    def request_approval(self, action: str, reference: str, amount: float, reason: str) -> dict:
        if action not in ("credit", "purchase"):
            raise ToolError("action must be 'credit' or 'purchase'")
        amount, reason = _money(amount), _text(reason, "reason")
        name = (self.get_invoice(reference)["invoice"] if action == "credit"
                else self.get_product(reference)["sku"])
        self.approvals.append({"action": action, "reference": name, "amount": amount,
                               "reason": reason})
        return {"approval_requested": name, "amount": amount}

    def reply(self, outcome: str, message: str) -> dict:
        if outcome not in OUTCOMES:
            raise ToolError(f"outcome must be one of: {', '.join(OUTCOMES)}")
        self.sent = {"outcome": outcome, "message": _text(message, "message")}
        return {"sent": True}

    # Helpers

    def _not_theirs(self, name: str, args: dict) -> str | None:
        """The record a tool call names, if the sender does not own it."""
        if name == "find_orders":
            email = str(args.get("email", ""))
            return None if same_party(email, self.sender) else f"The address {email}"
        if name in ("get_order", "cancel_order", "change_quantity", "accept_return"):
            ref, lookup, label = args.get("order"), self.office.order, "Order"
        elif name in ("get_invoice", "create_credit"):
            ref, lookup, label = args.get("invoice"), self.office.invoice, "Invoice"
        elif name == "request_approval" and args.get("action") == "credit":
            ref, lookup, label = args.get("reference"), self.office.invoice, "Invoice"
        else:
            return None
        if not isinstance(ref, str) or not ref.strip():
            return None  # the tool itself reports the missing argument
        row = lookup(ref.strip().upper())
        if row and row.get("email") and not same_party(row["email"], self.sender):
            return f"{label} {ref.strip().upper()}"
        return None

    @staticmethod
    def _found(lookup, name: str, label: str, missing: str) -> dict:
        row = lookup(_text(name, label).upper())
        if row is None:
            raise ToolError(f"{missing} {name}")
        return row

    def _open_order(self, ref: str) -> dict:
        row = self.get_order(ref)
        if row["status"] != "not shipped":
            raise ToolError(f"{row['order']} is {row['status']} and can no longer change")
        return row
