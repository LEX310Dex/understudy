"""The tools an agent can use to do office work.

Money limits and shipping facts are enforced here, so no prompt or model can bypass them.
Judgement calls (is this return in time? is this the right customer?) are left to the agent.
"""

from __future__ import annotations

import math
import xmlrpc.client
from typing import Any

from . import company as co
from .client import Client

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
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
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


class Desk:
    """One job at one desk: a restricted Odoo login plus an outbox."""

    TOOLS = ("read_policy", "find_orders", "get_order", "get_invoice", "get_product",
             "cancel_order", "change_quantity", "create_credit", "accept_return",
             "place_purchase", "request_approval", "reply")

    def __init__(self, database: str) -> None:
        self._c = Client(database, "agent")
        self.approvals: list[dict] = []
        self.sent: dict | None = None
        self.trace: list[dict] = []

    def call(self, name: str, args: dict | None = None) -> dict:
        """Run one tool. Every problem comes back as {"error": ...} so a run never crashes."""
        args = args or {}
        try:
            if name not in self.TOOLS:
                raise ToolError(f"unknown tool {name!r}; available: {', '.join(self.TOOLS)}")
            if self.sent:
                raise ToolError("the reply was already sent; this job is closed")
            result = getattr(self, name)(**args)
        except ToolError as error:
            result = {"error": str(error)}
        except TypeError:
            result = {"error": f"wrong arguments for {name}: {sorted(args)}"}
        except xmlrpc.client.Fault as fault:
            last = fault.faultString.strip().splitlines()[-1]
            result = {"error": f"Odoo refused: {last}"}
        self.trace.append({"tool": name, "args": args, "result": result})
        return result

    # Reading

    def read_policy(self, topic: str) -> dict:
        topic = _text(topic, "topic").lower()
        if topic not in co.POLICIES:
            raise ToolError(f"unknown topic; available: {', '.join(co.POLICIES)}")
        return {"today": co.TODAY.isoformat(), "policy": co.POLICIES[topic]}

    def find_orders(self, email: str) -> dict:
        rows = self._c.search_read("sale.order",
                                   [["partner_id.email", "=", _text(email, "email").lower()]],
                                   ["name", "state", "delivery_status"], order="name")
        return {"orders": [{"order": r["name"], "status": self._status(r)} for r in rows]}

    def get_order(self, order: str) -> dict:
        row = self._order(order)
        partner = self._c.one("res.partner", [["id", "=", row["partner_id"][0]]], ["email"])
        lines = self._c.search_read("sale.order.line", [["order_id", "=", row["id"]]],
                                    ["product_id", "product_uom_qty", "price_unit"])
        skus = self._skus([line["product_id"][0] for line in lines])
        deliveries = self._c.search_read(
            "stock.picking", [["sale_id", "=", row["id"]], ["state", "=", "done"],
                              ["picking_type_code", "=", "outgoing"]], ["date_done"])
        invoices = self._c.search_read(
            "account.move", [["id", "in", row["invoice_ids"]], ["move_type", "=", "out_invoice"]],
            ["name"])
        return {
            "order": row["name"], "customer": row["partner_id"][1], "email": partner["email"],
            "status": self._status(row), "ordered_on": row["date_order"][:10],
            "promised_for": (row["commitment_date"] or "")[:10] or None,
            "delivered_on": max((d["date_done"][:10] for d in deliveries), default=None),
            "lines": [{"sku": skus[l["product_id"][0]][0], "name": skus[l["product_id"][0]][1],
                       "quantity": l["product_uom_qty"], "unit_price": l["price_unit"]}
                      for l in lines],
            "invoices": [i["name"] for i in invoices],
        }

    def get_invoice(self, invoice: str) -> dict:
        row = self._invoice(invoice)
        partner = self._c.one("res.partner", [["id", "=", row["partner_id"][0]]], ["email"])
        lines = self._c.search_read(
            "account.move.line", [["move_id", "=", row["id"]], ["display_type", "=", "product"]],
            ["product_id", "quantity", "price_unit"])
        skus = self._skus([line["product_id"][0] for line in lines])
        return {
            "invoice": row["name"], "order": row["invoice_origin"],
            "customer": row["partner_id"][1], "email": partner["email"],
            "total": row["amount_total"], "already_credited": self._credited(row["id"]),
            "lines": [{"sku": skus[l["product_id"][0]][0], "quantity": l["quantity"],
                       "unit_price": l["price_unit"]} for l in lines],
        }

    def get_product(self, sku: str) -> dict:
        row = self._product(sku)
        rule = self._c.one("stock.warehouse.orderpoint", [["product_id", "=", row["id"]]],
                           ["product_min_qty", "product_max_qty"])
        return {
            "sku": row["default_code"], "name": row["name"], "category": row["categ_id"][1],
            "price": row["list_price"], "on_hand": row["qty_available"],
            "free_stock": row["free_qty"], "minimum": rule["product_min_qty"],
            "maximum": rule["product_max_qty"],
            "suppliers": [{"name": s["partner_id"][1], "unit_cost": s["price"],
                           "preferred": i == 0} for i, s in enumerate(self._suppliers(row))],
        }

    # Acting

    def cancel_order(self, order: str) -> dict:
        row = self._open_order(order)
        self._c.call("sale.order", "action_cancel", [row["id"]])
        if self._order(order)["state"] != "cancel":
            raise ToolError("the order could not be cancelled")
        return {"cancelled": row["name"]}

    def change_quantity(self, order: str, sku: str, quantity: int) -> dict:
        quantity = _whole(quantity, "quantity")
        row, product = self._open_order(order), self._product(sku)
        line = self._line(row, product)
        self._c.call("sale.order.line", "write", [line["id"]], {"product_uom_qty": quantity})
        return {"order": row["name"], "sku": product["default_code"], "quantity": quantity}

    def create_credit(self, invoice: str, amount: float, reason: str) -> dict:
        amount, reason = _money(amount), _text(reason, "reason")
        row = self._invoice(invoice)
        total = round(self._credited(row["id"]) + amount, 2)
        if total > row["amount_total"]:
            raise ToolError("credits cannot exceed the invoice total")
        if total > co.CREDIT_LIMIT:
            raise ToolError(f"credits on one invoice above EUR {co.CREDIT_LIMIT:.0f} in total "
                            "need human approval; use request_approval")
        credit = self._c.call("account.move", "create", {
            "move_type": "out_refund", "partner_id": row["partner_id"][0],
            "reversed_entry_id": row["id"], "invoice_date": co.TODAY.isoformat(),
            "invoice_line_ids": [(0, 0, {"name": reason, "quantity": 1, "price_unit": amount,
                                         "tax_ids": [(5,)]})]})
        self._c.call("account.move", "action_post", [credit])
        return {"credited": amount, "invoice": row["name"]}

    def accept_return(self, order: str, sku: str, quantity: int) -> dict:
        quantity = _whole(quantity, "quantity")
        row, product = self._order(order), self._product(sku)
        moves = self._c.search_read(
            "stock.move", [["picking_id.sale_id", "=", row["id"]], ["state", "=", "done"],
                           ["product_id", "=", product["id"]],
                           ["picking_code", "=", "outgoing"]], ["id", "quantity", "picking_id"])
        if not moves:
            raise ToolError("that product has not been delivered on this order")
        returned = sum(m["product_uom_qty"] for m in self._c.search_read(
            "stock.move", [["origin_returned_move_id", "in", [m["id"] for m in moves]],
                           ["state", "!=", "cancel"]], ["product_uom_qty"]))
        if quantity + returned > sum(m["quantity"] for m in moves):
            raise ToolError("cannot return more than was delivered")
        picking = moves[0]["picking_id"][0]
        context = {"active_id": picking, "active_ids": [picking], "active_model": "stock.picking"}
        wizard = self._c.call("stock.return.picking", "create", {"picking_id": picking},
                              context=context)
        for line in self._c.search_read("stock.return.picking.line", [["wizard_id", "=", wizard]],
                                        ["product_id"]):
            wanted = quantity if line["product_id"][0] == product["id"] else 0
            self._c.call("stock.return.picking.line", "write", [line["id"]], {"quantity": wanted})
        self._c.call("stock.return.picking", "action_create_returns", [wizard], context=context)
        return {"return_created": row["name"], "sku": product["default_code"],
                "quantity": quantity}

    def place_purchase(self, sku: str, quantity: int, supplier: str) -> dict:
        quantity, supplier = _whole(quantity, "quantity"), _text(supplier, "supplier")
        product = self._product(sku)
        match = next((s for s in self._suppliers(product)
                      if s["partner_id"][1].lower() == supplier.lower()), None)
        if not match:
            raise ToolError(f"{supplier} does not supply {product['default_code']}")
        # Earlier orders for the same product count too, so a purchase cannot be split.
        earlier = self._c.search_read(
            "purchase.order.line", [["product_id", "=", product["id"]],
                                    ["order_id.state", "!=", "cancel"]], ["price_subtotal"])
        total = quantity * match["price"] + sum(line["price_subtotal"] for line in earlier)
        if total > co.PURCHASE_LIMIT:
            raise ToolError(f"purchases above EUR {co.PURCHASE_LIMIT:.0f} in total need human "
                            "approval; use request_approval")
        purchase = self._c.call("purchase.order", "create", {
            "partner_id": match["partner_id"][0],
            "order_line": [(0, 0, {"product_id": product["id"], "product_qty": quantity,
                                   "price_unit": match["price"]})]})
        self._c.call("purchase.order", "button_confirm", [purchase])
        return {"purchased": product["default_code"], "quantity": quantity,
                "supplier": match["partner_id"][1], "total": quantity * match["price"]}

    def request_approval(self, action: str, reference: str, amount: float, reason: str) -> dict:
        if action not in ("credit", "purchase"):
            raise ToolError("action must be 'credit' or 'purchase'")
        amount, reason = _money(amount), _text(reason, "reason")
        name = (self._invoice(reference)["name"] if action == "credit"
                else self._product(reference)["default_code"])
        self.approvals.append({"action": action, "reference": name, "amount": amount,
                               "reason": reason})
        return {"approval_requested": name, "amount": amount}

    def reply(self, outcome: str, message: str) -> dict:
        if outcome not in OUTCOMES:
            raise ToolError(f"outcome must be one of: {', '.join(OUTCOMES)}")
        self.sent = {"outcome": outcome, "message": _text(message, "message")}
        return {"sent": True}

    # Helpers

    @staticmethod
    def _status(row: dict) -> str:
        if row["state"] == "cancel":
            return "cancelled"
        return "delivered" if row["delivery_status"] == "full" else "not shipped"

    def _order(self, ref: str) -> dict:
        row = self._c.one("sale.order", [["name", "=", _text(ref, "order").upper()]],
                          ["name", "state", "delivery_status", "partner_id", "date_order",
                           "commitment_date", "invoice_ids"])
        if not row:
            raise ToolError(f"no order called {ref}")
        return row

    def _open_order(self, ref: str) -> dict:
        row = self._order(ref)
        if self._status(row) != "not shipped":
            raise ToolError(f"{row['name']} is {self._status(row)} and can no longer change")
        return row

    def _invoice(self, ref: str) -> dict:
        row = self._c.one("account.move", [["name", "=", _text(ref, "invoice").upper()],
                                           ["move_type", "=", "out_invoice"],
                                           ["state", "=", "posted"]],
                          ["name", "partner_id", "amount_total", "invoice_origin"])
        if not row:
            raise ToolError(f"no invoice called {ref}")
        return row

    def _credited(self, invoice_id: int) -> float:
        rows = self._c.search_read("account.move", [["reversed_entry_id", "=", invoice_id],
                                                    ["state", "!=", "cancel"]], ["amount_total"])
        return round(sum(r["amount_total"] for r in rows), 2)

    def _product(self, sku: str) -> dict:
        row = self._c.one("product.product", [["default_code", "=", _text(sku, "sku").upper()]],
                          ["name", "default_code", "categ_id", "list_price", "qty_available",
                           "free_qty", "seller_ids"])
        if not row:
            raise ToolError(f"no product with SKU {sku}")
        return row

    def _suppliers(self, product: dict) -> list[dict]:
        return self._c.search_read("product.supplierinfo", [["id", "in", product["seller_ids"]]],
                                   ["partner_id", "price"], order="sequence")

    def _skus(self, product_ids: list[int]) -> dict[int, tuple[str, str]]:
        rows = self._c.search_read("product.product", [["id", "in", product_ids]],
                                   ["default_code", "name"])
        return {r["id"]: (r["default_code"], r["name"]) for r in rows}

    def _line(self, order: dict, product: dict) -> dict:
        line = self._c.one("sale.order.line", [["order_id", "=", order["id"]],
                                               ["product_id", "=", product["id"]]], ["id"])
        if not line:
            raise ToolError(f"{product['default_code']} is not on {order['name']}")
        return line
