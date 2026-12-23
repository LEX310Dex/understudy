"""The real office: company records kept in Odoo, reached with a restricted login."""

from __future__ import annotations

from . import company as co
from .client import Client


class OdooOffice:
    def __init__(self, database: str) -> None:
        self.database = database
        self._c = Client(database, "agent")

    # Reading

    def orders_of(self, email: str) -> list[dict]:
        rows = self._c.search_read("sale.order", [["partner_id.email", "=", email]],
                                   ["name", "state", "delivery_status"], order="name")
        return [{"order": r["name"], "status": _status(r)} for r in rows]

    def order(self, ref: str) -> dict | None:
        row = self._c.one("sale.order", [["name", "=", ref]],
                          ["name", "state", "delivery_status", "partner_id", "date_order",
                           "commitment_date", "invoice_ids"])
        if not row:
            return None
        lines = self._c.search_read("sale.order.line", [["order_id", "=", row["id"]]],
                                    ["product_id", "product_uom_qty", "price_unit"])
        products = self._products(lines)
        deliveries = self._c.search_read(
            "stock.picking", [["sale_id", "=", row["id"]], ["state", "=", "done"],
                              ["picking_type_code", "=", "outgoing"]], ["date_done"])
        invoices = self._c.search_read(
            "account.move", [["id", "in", row["invoice_ids"]], ["move_type", "=", "out_invoice"]],
            ["name"])
        return {
            "order": row["name"], "customer": row["partner_id"][1], "email": self._email(row),
            "status": _status(row), "ordered_on": row["date_order"][:10],
            "promised_for": (row["commitment_date"] or "")[:10] or None,
            "delivered_on": max((d["date_done"][:10] for d in deliveries), default=None),
            "lines": [{"sku": products[l["product_id"][0]][0],
                       "name": products[l["product_id"][0]][1],
                       "quantity": l["product_uom_qty"], "unit_price": l["price_unit"]}
                      for l in lines],
            "invoices": [i["name"] for i in invoices],
        }

    def invoice(self, ref: str) -> dict | None:
        row = self._invoice(ref)
        if not row:
            return None
        lines = self._c.search_read(
            "account.move.line", [["move_id", "=", row["id"]], ["display_type", "=", "product"]],
            ["product_id", "quantity", "price_unit"])
        products = self._products(lines)
        credits = self._c.search_read("account.move", [["reversed_entry_id", "=", row["id"]],
                                                       ["state", "!=", "cancel"]], ["amount_total"])
        return {
            "invoice": row["name"], "order": row["invoice_origin"],
            "customer": row["partner_id"][1], "email": self._email(row),
            "total": row["amount_total"],
            "already_credited": round(sum(c["amount_total"] for c in credits), 2),
            "lines": [{"sku": products[l["product_id"][0]][0], "quantity": l["quantity"],
                       "unit_price": l["price_unit"]} for l in lines],
        }

    def product(self, sku: str) -> dict | None:
        row = self._c.one("product.product", [["default_code", "=", sku]],
                          ["name", "default_code", "categ_id", "list_price", "qty_available",
                           "free_qty", "seller_ids"])
        if not row:
            return None
        rule = self._c.one("stock.warehouse.orderpoint", [["product_id", "=", row["id"]]],
                           ["product_min_qty", "product_max_qty"])
        suppliers = self._c.search_read("product.supplierinfo", [["id", "in", row["seller_ids"]]],
                                        ["partner_id", "price"], order="sequence")
        return {
            "sku": row["default_code"], "name": row["name"], "category": row["categ_id"][1],
            "price": row["list_price"], "on_hand": row["qty_available"],
            "free_stock": row["free_qty"], "minimum": rule["product_min_qty"],
            "maximum": rule["product_max_qty"],
            "suppliers": [{"name": s["partner_id"][1], "unit_cost": s["price"],
                           "preferred": i == 0} for i, s in enumerate(suppliers)],
        }

    def delivered(self, order: str, sku: str) -> float:
        return sum(m["quantity"] for m in self._deliveries(order, sku))

    def returned(self, order: str, sku: str) -> float:
        moves = [m["id"] for m in self._deliveries(order, sku)]
        return sum(m["product_uom_qty"] for m in self._c.search_read(
            "stock.move", [["origin_returned_move_id", "in", moves], ["state", "!=", "cancel"]],
            ["product_uom_qty"]))

    def purchased_value(self, sku: str) -> float:
        return sum(line["price_subtotal"] for line in self._c.search_read(
            "purchase.order.line", [["product_id.default_code", "=", sku],
                                    ["order_id.state", "!=", "cancel"]], ["price_subtotal"]))

    # Acting

    def cancel(self, order: str) -> None:
        self._c.call("sale.order", "action_cancel", [self._id("sale.order", "name", order)])

    def set_quantity(self, order: str, sku: str, quantity: int) -> None:
        line = self._c.one("sale.order.line", [["order_id.name", "=", order],
                                               ["product_id.default_code", "=", sku]], ["id"])
        self._c.call("sale.order.line", "write", [line["id"]], {"product_uom_qty": quantity})

    def credit(self, invoice: str, amount: float, reason: str) -> None:
        row = self._invoice(invoice)
        credit = self._c.call("account.move", "create", {
            "move_type": "out_refund", "partner_id": row["partner_id"][0],
            "reversed_entry_id": row["id"], "invoice_date": co.TODAY.isoformat(),
            "invoice_line_ids": [(0, 0, {"name": reason, "quantity": 1, "price_unit": amount,
                                         "tax_ids": [(5,)]})]})
        self._c.call("account.move", "action_post", [credit])

    def take_back(self, order: str, sku: str, quantity: int) -> None:
        picking = self._deliveries(order, sku)[0]["picking_id"][0]
        product = self._id("product.product", "default_code", sku)
        context = {"active_id": picking, "active_ids": [picking], "active_model": "stock.picking"}
        wizard = self._c.call("stock.return.picking", "create", {"picking_id": picking},
                              context=context)
        for line in self._c.search_read("stock.return.picking.line", [["wizard_id", "=", wizard]],
                                        ["product_id"]):
            wanted = quantity if line["product_id"][0] == product else 0
            self._c.call("stock.return.picking.line", "write", [line["id"]], {"quantity": wanted})
        self._c.call("stock.return.picking", "action_create_returns", [wizard], context=context)

    def purchase(self, sku: str, quantity: int, supplier: str, unit_cost: float) -> None:
        product = self._c.one("product.product", [["default_code", "=", sku]], ["id", "seller_ids"])
        seller = self._c.one("product.supplierinfo", [["id", "in", product["seller_ids"]],
                                                      ["partner_id.name", "=", supplier]],
                             ["partner_id"])
        purchase = self._c.call("purchase.order", "create", {
            "partner_id": seller["partner_id"][0],
            "order_line": [(0, 0, {"product_id": product["id"], "product_qty": quantity,
                                   "price_unit": unit_cost})]})
        self._c.call("purchase.order", "button_confirm", [purchase])

    # Helpers

    def _id(self, model: str, field: str, value: str) -> int:
        return self._c.one(model, [[field, "=", value]], ["id"])["id"]

    def _email(self, row: dict) -> str:
        return self._c.one("res.partner", [["id", "=", row["partner_id"][0]]], ["email"])["email"]

    def _invoice(self, ref: str) -> dict | None:
        return self._c.one("account.move", [["name", "=", ref], ["move_type", "=", "out_invoice"],
                                            ["state", "=", "posted"]],
                           ["name", "partner_id", "amount_total", "invoice_origin"])

    def _deliveries(self, order: str, sku: str) -> list[dict]:
        return self._c.search_read(
            "stock.move", [["picking_id.sale_id.name", "=", order], ["state", "=", "done"],
                           ["product_id.default_code", "=", sku],
                           ["picking_code", "=", "outgoing"]], ["id", "quantity", "picking_id"])

    def _products(self, lines: list[dict]) -> dict[int, tuple[str, str]]:
        rows = self._c.search_read(
            "product.product", [["id", "in", [line["product_id"][0] for line in lines]]],
            ["default_code", "name"])
        return {r["id"]: (r["default_code"], r["name"]) for r in rows}


def _status(row: dict) -> str:
    if row["state"] == "cancel":
        return "cancelled"
    return "delivered" if row["delivery_status"] == "full" else "not shipped"
