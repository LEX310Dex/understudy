"""The practice office: the same company in memory, for training where Odoo cannot run.

It must answer exactly like `OdooOffice`; tests/test_sim.py replays recorded Odoo sessions to
prove it. Pure Python with no dependencies.
"""

from __future__ import annotations

from collections import Counter

from . import judge as j
from .company import World
from .judge import Facts
from .tools import Desk


class SimOffice:
    def __init__(self, world: World) -> None:
        self.world = world
        self._lines = {o.ref: dict(o.lines) for o in world.orders}
        self._cancelled: set[str] = set()
        self._credits: list[tuple[str, float]] = []
        self._returns: list[tuple[str, str, int]] = []
        self._purchases: list[tuple[str, str, int, float]] = []
        self._order_of = {o.invoice: o for o in world.orders if o.invoice}
        self._reserved: Counter = Counter()
        for order in world.orders:
            if not order.delivered:
                self._reserved.update(dict(order.lines))

    # Reading

    def orders_of(self, email: str) -> list[dict]:
        return [{"order": o.ref, "status": self._status(o.ref)}
                for o in sorted(self.world.orders, key=lambda o: o.ref)
                if self.world.customers[o.customer] == email]

    def order(self, ref: str) -> dict | None:
        order = self.world.order.get(ref)
        if not order:
            return None
        return {
            "order": ref, "customer": order.customer,
            "email": self.world.customers[order.customer], "status": self._status(ref),
            "ordered_on": order.ordered.isoformat(),
            "promised_for": order.promised.isoformat() if order.promised else None,
            "delivered_on": order.delivered.isoformat() if order.delivered else None,
            "lines": [{"sku": sku, "name": self.world.product[sku].name, "quantity": float(q),
                       "unit_price": float(self.world.product[sku].price)}
                      for sku, q in self._lines[ref].items()],
            "invoices": [order.invoice] if order.invoice else [],
        }

    def invoice(self, ref: str) -> dict | None:
        order = self._order_of.get(ref)
        if not order:
            return None
        prices = {sku: float(order.billed.get(sku, self.world.product[sku].price))
                  for sku, _ in order.lines}
        return {
            "invoice": ref, "order": order.ref, "customer": order.customer,
            "email": self.world.customers[order.customer],
            "total": sum(prices[sku] * q for sku, q in order.lines),
            "already_credited": round(sum(a for i, a in self._credits if i == ref), 2),
            "lines": [{"sku": sku, "quantity": float(q), "unit_price": prices[sku]}
                      for sku, q in order.lines],
        }

    def product(self, sku: str) -> dict | None:
        product = self.world.product.get(sku)
        if not product:
            return None
        return {
            "sku": sku, "name": product.name,
            "category": "Consumables" if product.consumable else "Equipment",
            "price": float(product.price), "on_hand": float(product.on_hand),
            # Odoo cannot reserve more than it has, so free stock never goes below zero.
            "free_stock": float(max(0, product.on_hand - self._reserved[sku])),
            "minimum": float(product.minimum), "maximum": float(product.maximum),
            "suppliers": [{"name": s, "unit_cost": float(product.cost - i), "preferred": i == 0}
                          for i, s in enumerate(product.suppliers)],
        }

    def delivered(self, order: str, sku: str) -> float:
        return self._lines[order].get(sku, 0) if self.world.order[order].delivered else 0

    def returned(self, order: str, sku: str) -> float:
        return sum(q for o, s, q in self._returns if (o, s) == (order, sku))

    def purchased_value(self, sku: str) -> float:
        return sum(q * cost for _, s, q, cost in self._purchases if s == sku)

    # Acting

    def cancel(self, order: str) -> None:
        self._cancelled.add(order)
        self._reserved.subtract(self._lines[order])

    def set_quantity(self, order: str, sku: str, quantity: int) -> None:
        self._reserved[sku] += quantity - self._lines[order][sku]
        self._lines[order][sku] = quantity

    def credit(self, invoice: str, amount: float, reason: str) -> None:
        self._credits.append((invoice, amount))

    def take_back(self, order: str, sku: str, quantity: int) -> None:
        self._returns.append((order, sku, quantity))

    def purchase(self, sku: str, quantity: int, supplier: str, unit_cost: float) -> None:
        self._purchases.append((supplier, sku, quantity, unit_cost))

    # Judging

    def facts(self) -> Facts:
        """The same facts the judge reads from Odoo, for records that can change."""
        facts: Facts = Counter()
        for order in self.world.orders:
            cancelled = order.ref in self._cancelled
            facts[j.order_fact(order.ref, "cancel" if cancelled else "sale")] += 1
            for sku, quantity in self._lines[order.ref].items():
                facts[j.line_fact(order.ref, sku, quantity, self.world.product[sku].price)] += 1
                if not cancelled:
                    facts[j.delivery_fact(order.ref, sku, quantity,
                                          "done" if order.delivered else "pending")] += 1
        facts.update(j.credit_fact(*c) for c in self._credits)
        facts.update(j.return_fact(*r) for r in self._returns)
        facts.update(j.purchase_fact(s, sku, q) for s, sku, q, _ in self._purchases)
        return facts

    def _status(self, ref: str) -> str:
        if ref in self._cancelled:
            return "cancelled"
        return "delivered" if self.world.order[ref].delivered else "not shipped"


class SimRoom:
    """Like `Room`, but a fresh company takes no time, so every job gets its own."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.before = SimOffice(world).facts()

    def fresh(self) -> Desk:
        self._office = SimOffice(self.world)
        return Desk(self._office)

    def facts(self) -> Facts:
        return self._office.facts()

    def accept(self, facts: Facts) -> None:
        pass

    def close(self) -> None:
        pass
