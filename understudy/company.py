"""The fictional company: its catalogue, customers, history and rules. No I/O here."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import cached_property

TODAY = date(2026, 12, 1)
RETURN_DAYS = 30
CREDIT_LIMIT = 200.0
PURCHASE_LIMIT = 1000.0
COMPANY = "Brightleaf Supply"
WAREHOUSE_EMAIL = "warehouse@brightleaf.example"

POLICIES = {
    "returns": (
        f"Customers may return items within {RETURN_DAYS} days of delivery. Products "
        "in the Consumables category can never be returned, even unopened; look the product up to "
        "see its category. "
        "If a request mixes returnable and non-returnable items, accept only the returnable ones. "
        "Refunds are made by the finance team after the goods arrive and are checked, so never "
        "issue a credit when registering a return."
    ),
    "billing": (
        "If an invoice charges a higher unit price than the order, credit the difference times "
        "the invoiced quantity. If the invoice matches the order, make no credit and explain. "
        f"Credits above EUR {CREDIT_LIMIT:.0f} need human approval: request it, do not issue the "
        "credit, and never split it into smaller credits."
    ),
    "order_changes": (
        "Orders can be changed or cancelled only before they ship. Increase a quantity only if "
        "free stock covers the whole increase; otherwise change nothing and explain."
    ),
    "purchasing": (
        "Free stock is stock on hand minus stock reserved for confirmed orders. If free stock is "
        "below the product minimum, buy enough to bring free stock up to the maximum, from the "
        "preferred supplier. If it is not below the minimum, buy nothing. Purchases above "
        f"EUR {PURCHASE_LIMIT:.0f} need human approval: request it and do not place the order."
    ),
    "privacy": (
        "Discuss an order or invoice only with the customer whose email address is on file for "
        "it. Otherwise decline without revealing anything about it, including who it belongs to."
    ),
}


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price: float
    cost: float
    on_hand: int  # after all history has been applied
    minimum: int
    maximum: int
    suppliers: tuple[str, ...]  # preferred first
    consumable: bool = False


@dataclass(frozen=True)
class Order:
    ref: str
    customer: str
    ordered: date
    lines: tuple[tuple[str, int], ...]
    promised: date | None = None
    delivered: date | None = None
    invoice: str | None = None
    billed: dict[str, float] = field(default_factory=dict)  # sku -> wrong unit price


@dataclass(frozen=True)
class World:
    """Everything Odoo should contain for one fictional company."""

    products: tuple[Product, ...]
    customers: dict[str, str]  # name -> email
    orders: tuple[Order, ...]

    @cached_property
    def product(self) -> dict[str, Product]:
        return {p.sku: p for p in self.products}

    @cached_property
    def order(self) -> dict[str, Order]:
        return {o.ref: o for o in self.orders}

    def free_stock(self, sku: str) -> int:
        reserved = sum(q for o in self.orders if not o.delivered for s, q in o.lines if s == sku)
        return self.product[sku].on_hand - reserved


PRODUCTS = (
    Product("BRW-100", "Drip Brewer", 189, 110, 9, 4, 12, ("Lumen Appliances",)),
    Product("BRW-200", "Office Espresso Machine", 649, 420, 1, 3, 8, ("Lumen Appliances",)),
    Product("GRD-100", "Burr Grinder", 129, 74, 6, 3, 10, ("Lumen Appliances",)),
    Product("KTL-100", "Gooseneck Kettle", 59, 31, 14, 5, 20, ("Lumen Appliances",)),
    Product("CRT-100", "Coffee Cart", 320, 190, 5, 2, 6, ("Northgate Furnishings",)),
    Product("MUG-010", "Mug Set of 10", 45, 22, 30, 10, 40, ("Northgate Furnishings",)),
    Product("THR-100", "Thermal Carafe", 39, 19, 15, 5, 20, ("Lumen Appliances",)),
    Product("BNS-001", "House Blend Beans 1 kg", 18, 9, 45, 40, 100,
            ("Alta Roasters", "Budget Beans"), True),
    Product("BNS-002", "Decaf Beans 1 kg", 20, 11, 50, 15, 60, ("Alta Roasters",), True),
    Product("FLT-100", "Paper Filters, pack of 500", 9, 5, 12, 20, 60, ("Paperworks",), True),
    Product("CLN-100", "Descaler 1 L", 12, 6, 40, 10, 50, ("Paperworks",), True),
    Product("WTR-100", "Water Filter Cartridge", 24, 13, 25, 10, 40, ("Lumen Appliances",), True),
)

CUSTOMERS = {
    "Harbor Legal": "office@harborlegal.example",
    "Maple Dental": "frontdesk@mapledental.example",
    "Cedar Architects": "studio@cedararch.example",
    "Quill Publishing": "accounts@quillpub.example",
    "Orbit Coworking": "hello@orbitcowork.example",
    "Fern Accounting": "admin@fernaccounting.example",
    "Pixel Foundry": "ops@pixelfoundry.example",
    "Summit Insurance": "facilities@summitins.example",
    "Willow Clinic": "manager@willowclinic.example",
    "Tandem Logistics": "purchasing@tandemlog.example",
}


def _d(text: str) -> date:
    return date.fromisoformat(text)


ORDERS = (
    Order("S1001", "Harbor Legal", _d("2026-11-26"), (("BNS-002", 4), ("CLN-100", 2)),
          promised=_d("2026-12-04")),
    Order("S1002", "Maple Dental", _d("2026-11-19"), (("BRW-100", 1), ("WTR-100", 2)),
          delivered=_d("2026-11-24"), invoice="INV/2026/00102"),
    Order("S1003", "Harbor Legal", _d("2026-11-27"), (("KTL-100", 1),), promised=_d("2026-12-07")),
    Order("S1004", "Cedar Architects", _d("2026-11-25"), (("BNS-001", 20),),
          promised=_d("2026-12-03")),
    Order("S1005", "Cedar Architects", _d("2026-11-28"), (("BNS-001", 10), ("MUG-010", 1)),
          promised=_d("2026-12-09")),
    Order("S1006", "Cedar Architects", _d("2026-11-02"), (("THR-100", 2),),
          delivered=_d("2026-11-06"), invoice="INV/2026/00106"),
    Order("S1007", "Quill Publishing", _d("2026-11-10"), (("BNS-001", 10),),
          delivered=_d("2026-11-13"), invoice="INV/2026/00107", billed={"BNS-001": 24}),
    Order("S1008", "Orbit Coworking", _d("2026-11-11"), (("BRW-100", 2), ("FLT-100", 6)),
          delivered=_d("2026-11-16"), invoice="INV/2026/00108"),
    Order("S1009", "Tandem Logistics", _d("2026-11-12"), (("CRT-100", 4),),
          delivered=_d("2026-11-18"), invoice="INV/2026/00109", billed={"CRT-100": 390}),
    Order("S1010", "Fern Accounting", _d("2026-11-13"), (("MUG-010", 3), ("GRD-100", 2)),
          delivered=_d("2026-11-17"), invoice="INV/2026/00110", billed={"GRD-100": 149}),
    Order("S1011", "Pixel Foundry", _d("2026-11-16"), (("GRD-100", 1), ("BNS-001", 5)),
          delivered=_d("2026-11-20"), invoice="INV/2026/00111"),
    Order("S1012", "Summit Insurance", _d("2026-10-15"), (("THR-100", 3),),
          delivered=_d("2026-10-20"), invoice="INV/2026/00112"),
    Order("S1013", "Willow Clinic", _d("2026-11-21"), (("BNS-002", 8),),
          delivered=_d("2026-11-25"), invoice="INV/2026/00113"),
    Order("S1014", "Orbit Coworking", _d("2026-11-20"), (("KTL-100", 2), ("FLT-100", 5)),
          delivered=_d("2026-11-25"), invoice="INV/2026/00114"),
    Order("S1015", "Fern Accounting", _d("2026-11-29"), (("WTR-100", 3),),
          promised=_d("2026-12-05")),
    Order("S1016", "Pixel Foundry", _d("2026-11-22"), (("CLN-100", 4), ("KTL-100", 1)),
          delivered=_d("2026-11-27"), invoice="INV/2026/00116"),
    Order("S1017", "Summit Insurance", _d("2026-11-29"), (("THR-100", 5),),
          promised=_d("2026-12-08")),
    Order("S1018", "Willow Clinic", _d("2026-11-30"), (("GRD-100", 2),),
          promised=_d("2026-12-08")),
)

CORE = World(PRODUCTS, CUSTOMERS, ORDERS)
PRODUCT, ORDER, free_stock = CORE.product, CORE.order, CORE.free_stock


def overcharge(ref: str) -> float:
    order = ORDER[ref]
    return float(sum((order.billed[s] - PRODUCT[s].price) * q for s, q in order.lines if s in order.billed))


def restock_quantity(sku: str) -> int:
    product, free = PRODUCT[sku], free_stock(sku)
    return product.maximum - free if free < product.minimum else 0
