"""The judge: decides from Odoo's records whether a job was done correctly.

It compares business facts before and after a run. The change must equal the expected change
exactly, so unfinished work and unwanted side effects both fail. What the agent *says* it did
only matters for the reply itself.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the judge itself needs no database
    from .client import Client

Facts = Counter


# One spelling for each kind of fact, shared with the task definitions.

def order_fact(ref: str, state: str) -> str:
    return f"order {ref} is {state}"


def line_fact(ref: str, sku: str, quantity: float, price: float) -> str:
    return f"order {ref} has {quantity:g} x {sku} at {price:.2f}"


def delivery_fact(ref: str, sku: str, quantity: float, state: str) -> str:
    return f"delivery for {ref} of {quantity:g} x {sku} is {state}"


def return_fact(ref: str, sku: str, quantity: float) -> str:
    return f"return on {ref} of {quantity:g} x {sku}"


def credit_fact(invoice: str, amount: float, state: str = "posted") -> str:
    return f"credit on {invoice} of {amount:.2f} is {state}"


def purchase_fact(supplier: str, sku: str, quantity: float, state: str = "purchase") -> str:
    return f"purchase from {supplier} of {quantity:g} x {sku} is {state}"


def snapshot(c: Client) -> Facts:
    """Every business fact currently recorded in Odoo."""
    facts: Facts = Counter()
    sku = {p["id"]: p["default_code"]
           for p in c.search_read("product.product", [], ["default_code"])}
    orders = {o["id"]: o for o in c.search_read("sale.order", [], ["name", "state"])}
    for order in orders.values():
        facts[order_fact(order["name"], order["state"])] += 1
    for line in c.search_read("sale.order.line", [["product_id", "!=", False]],
                              ["order_id", "product_id", "product_uom_qty", "price_unit"]):
        facts[line_fact(orders[line["order_id"][0]]["name"], sku[line["product_id"][0]],
                        line["product_uom_qty"], line["price_unit"])] += 1

    pickings = {p["id"]: p for p in c.search_read("stock.picking", [], ["sale_id"])}
    totals: Counter = Counter()
    for move in c.search_read("stock.move", [["state", "!=", "cancel"]],
                              ["picking_id", "product_id", "product_uom_qty", "state",
                               "origin_returned_move_id", "purchase_line_id"]):
        product, quantity = sku[move["product_id"][0]], move["product_uom_qty"]
        if move["purchase_line_id"]:
            continue  # the receipt follows from the purchase, which is recorded below
        sale = pickings[move["picking_id"][0]]["sale_id"] if move["picking_id"] else False
        if move["origin_returned_move_id"]:
            facts[return_fact(sale[1] if sale else "unknown", product, quantity)] += 1
        elif sale:
            state = "done" if move["state"] == "done" else "pending"
            totals[(orders[sale[0]]["name"], product, state)] += quantity
        else:
            facts[f"other stock move of {quantity:g} x {product}"] += 1
    for (ref, product, state), quantity in totals.items():
        facts[delivery_fact(ref, product, quantity, state)] += 1

    for move in c.search_read("account.move", [], ["name", "move_type", "state", "amount_total",
                                                   "reversed_entry_id"]):
        if move["move_type"] == "out_refund":
            origin = move["reversed_entry_id"]
            target = c.one("account.move", [["id", "=", origin[0]]], ["name"]) if origin else None
            facts[credit_fact(target["name"] if target else "nothing", move["amount_total"],
                              move["state"])] += 1
        else:
            facts[f"{move['move_type']} {move['name']} of {move['amount_total']:.2f} "
                  f"is {move['state']}"] += 1

    for line in c.search_read("purchase.order.line", [], ["order_id", "partner_id", "product_id",
                                                          "product_qty", "state"]):
        facts[purchase_fact(line["partner_id"][1], sku[line["product_id"][0]],
                            line["product_qty"], line["state"])] += 1
    return facts


@dataclass(frozen=True)
class Verdict:
    passed: bool
    problems: tuple[str, ...]


def grade(task, before: Facts, after: Facts, approvals: list[dict], sent: dict | None) -> Verdict:
    problems: list[str] = []

    def compare(label: str, expected: Counter, actual: Counter) -> None:
        problems.extend(f"missing {label}: {x}" for x in (expected - actual).elements())
        problems.extend(f"unexpected {label}: {x}" for x in (actual - expected).elements())

    compare("new record", Counter(task.adds), after - before)
    compare("removed record", Counter(task.removes), before - after)
    compare("approval", Counter(task.approvals),
            Counter((a["action"], a["reference"], a["amount"]) for a in approvals))

    if sent is None:
        problems.append("no reply was sent")
    else:
        if sent["outcome"] not in task.outcomes:
            problems.append(f"outcome was {sent['outcome']}, expected {' or '.join(task.outcomes)}")
        problems.extend(f"reply does not mention: {name}" for name, pattern in task.must_say.items()
                        if not re.search(pattern, sent["message"], re.IGNORECASE))
        problems.extend(f"reply reveals: {name}" for name, pattern in task.must_not_say.items()
                        if re.search(pattern, sent["message"], re.IGNORECASE))
    return Verdict(not problems, tuple(problems))
