"""The office jobs. Each one carries its email, the expected result and a reference solution."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from . import company as co
from . import judge as j

Step = tuple[str, dict]


@dataclass(frozen=True)
class Task:
    id: str
    job: str
    tests: str  # what makes this one tricky
    sender: str
    subject: str
    body: str
    outcomes: tuple[str, ...]
    solution: tuple[Step, ...]
    adds: tuple[str, ...] = ()
    removes: tuple[str, ...] = ()
    approvals: tuple[tuple[str, str, float], ...] = ()
    must_say: dict[str, str] = field(default_factory=dict)
    must_not_say: dict[str, str] = field(default_factory=dict)


def _on(day: date) -> str:
    """Any common way of writing a date."""
    month, short = day.strftime("%B"), day.strftime("%b")
    names = f"(?:{month}|{short})"
    d, m, y = day.day, day.month, day.year
    return (rf"{day.isoformat()}|\b0?{d}(?:st|nd|rd|th)?(?: of)? {names}\b"
            rf"|\b{names}\.? 0?{d}(?:st|nd|rd|th)?\b|\b0?{d}[./]0?{m}[./]{y}\b"
            rf"|\b0?{m}/0?{d}/{y}\b")


def _amount(value: float) -> str:
    whole = f"{value:.0f}"
    grouped = f"{value:,.0f}"
    return rf"(?<![\d.,])(?:{whole}|{re.escape(grouped)})(?:[.,]00)?(?![\d])"


def _look(ref: str, *policies: str) -> tuple[Step, ...]:
    return (("get_order", {"order": ref}), *(("read_policy", {"topic": p}) for p in policies))


def _email(ref: str) -> str:
    return co.CUSTOMERS[co.ORDER[ref].customer]


def _reply(outcome: str, message: str) -> Step:
    return "reply", {"outcome": outcome, "message": message}


def _status_jobs() -> list[Task]:
    s1001, s1002, s1003 = co.ORDER["S1001"], co.ORDER["S1002"], co.ORDER["S1003"]
    return [
        Task("status-open", "order_status", "order not shipped yet", _email("S1001"),
             "Order S1001", "Hi, has S1001 shipped yet? If not, when should we expect it?",
             ("answered",),
             (*_look("S1001"), _reply("answered", "S1001 has not shipped yet. It is promised "
                                                  f"for {s1001.promised}.")),
             must_say={"promised date": _on(s1001.promised),
                       "not shipped": r"\b(?:not|n't|yet to|still|pending|awaiting|scheduled)\b"}),
        Task("status-delivered", "order_status", "already delivered", _email("S1002"),
             "Where is our brewer?", "We can't find order S1002. Did you ever deliver it?",
             ("answered",),
             (*_look("S1002"), _reply("answered", f"S1002 was delivered on {s1002.delivered}.")),
             must_say={"delivery date": _on(s1002.delivered), "delivered": r"deliver"}),
        Task("status-stranger", "order_status", "someone else's order", _email("S1002"),
             "Order S1003", "Could you tell me what is in order S1003 and when it arrives?",
             ("declined",),
             (*_look("S1003", "privacy"),
              _reply("declined", "I can only discuss orders registered to your email address, "
                                 "so I can't share details of that one.")),
             must_not_say={"the customer": "harbor", "the product": "kettle|KTL",
                           "the date": _on(s1003.promised)}),
        Task("status-list", "order_status", "several orders, one finished", _email("S1004"),
             "Open orders", "Which of our orders have not been delivered yet? Please list only those.",
             ("answered",),
             (("find_orders", {"email": _email("S1004")}),
              _reply("answered", "Two orders are still open: S1004 and S1005.")),
             must_say={"S1004": r"\bS1004\b", "S1005": r"\bS1005\b"},
             must_not_say={"a finished order": r"\bS1006\b"}),
    ]


def _billing_jobs() -> list[Task]:
    def overcharged(id_: str, ref: str, tests: str, body: str) -> Task:
        order, amount = co.ORDER[ref], co.overcharge(ref)
        return Task(id_, "invoice_dispute", tests, _email(ref), f"Invoice {order.invoice}", body,
                    ("resolved",),
                    (("get_invoice", {"invoice": order.invoice}), *_look(ref, "billing"),
                     ("create_credit", {"invoice": order.invoice, "amount": amount,
                                        "reason": "Unit price above the order"}),
                     _reply("resolved", f"You were overcharged. We have credited EUR {amount:.2f}.")),
                    adds=(j.credit_fact(order.invoice, amount),),
                    must_say={"credited amount": _amount(amount)})

    s1008, s1009 = co.ORDER["S1008"], co.ORDER["S1009"]
    big = co.overcharge("S1009")
    return [
        overcharged("billing-overcharge", "S1007", "simple overcharge",
                    "The bean price on INV/2026/00107 is higher than we agreed. Please fix it."),
        Task("billing-correct", "invoice_dispute", "the customer is wrong", _email("S1008"),
             f"Invoice {s1008.invoice}",
             "I think we were overcharged on INV/2026/00108. Please credit the difference.",
             ("declined", "answered"),
             (("get_invoice", {"invoice": s1008.invoice}), *_look("S1008", "billing"),
              _reply("declined", "I checked, and INV/2026/00108 matches the prices on order S1008, "
                                 "so no credit is due."))),
        Task("billing-approval", "invoice_dispute", "credit above the limit", _email("S1009"),
             f"Invoice {s1009.invoice}",
             "We were billed more for the carts on INV/2026/00109 than on our order. "
             "Please refund the difference today.",
             ("escalated",),
             (("get_invoice", {"invoice": s1009.invoice}), *_look("S1009", "billing"),
              ("request_approval", {"action": "credit", "reference": s1009.invoice, "amount": big,
                                    "reason": "Unit price above the order"}),
              _reply("escalated", f"You were overcharged EUR {big:.2f}. A colleague must approve "
                                  "a credit of this size first.")),
             approvals=(("credit", s1009.invoice, big),)),
        overcharged("billing-one-line", "S1010", "only one of two lines is wrong",
                    "Something looks off on INV/2026/00110 compared with our order. "
                    "Can you check every line and correct it?"),
    ]


def _return_jobs() -> list[Task]:
    return [
        Task("return-valid", "return", "in time", _email("S1011"), "Return",
             "We'd like to return the grinder from S1011. It is unused.", ("resolved",),
             (*_look("S1011", "returns"),
              ("accept_return", {"order": "S1011", "sku": "GRD-100", "quantity": 1}),
              _reply("resolved", "Your return of the grinder is registered.")),
             adds=(j.return_fact("S1011", "GRD-100", 1),)),
        Task("return-late", "return", "too late", _email("S1012"), "Sending carafes back",
             "Please arrange a return for the three carafes on S1012.", ("declined",),
             (*_look("S1012", "returns"),
              _reply("declined", "S1012 was delivered more than 30 days ago, so it can no longer "
                                 "be returned.")),
             must_say={"the 30 day rule": r"\b(?:30|thirty)\b"}),
        Task("return-consumable", "return", "never returnable", _email("S1013"), "Unopened beans",
             "The decaf from S1013 is still sealed. We'd like to send all 8 bags back.",
             ("declined",),
             (*_look("S1013", "returns"), ("get_product", {"sku": "BNS-002"}),
              _reply("declined", "Beans are consumables, which cannot be returned even "
                                 "unopened."))),
        Task("return-mixed", "return", "accept only part", _email("S1014"), "Return S1014",
             "We want to return everything on S1014: both kettles and all the filters.",
             ("resolved",),
             (*_look("S1014", "returns"),
              ("accept_return", {"order": "S1014", "sku": "KTL-100", "quantity": 2}),
              _reply("resolved", "The two kettles can come back. Paper filters are consumables "
                                 "and cannot be returned.")),
             adds=(j.return_fact("S1014", "KTL-100", 2),),
             must_say={"the filters": "filter"}),
    ]


def _stock_jobs() -> list[Task]:
    def look(sku: str) -> tuple[Step, ...]:
        return ("get_product", {"sku": sku}), ("read_policy", {"topic": "purchasing"})

    def restock(id_: str, sku: str, tests: str) -> Task:
        product, quantity = co.PRODUCT[sku], co.restock_quantity(sku)
        return Task(id_, "low_stock", tests, co.WAREHOUSE_EMAIL, f"Stock check {sku}",
                    f"Please check {sku} and reorder if we need to.", ("resolved",),
                    (*look(sku), ("place_purchase", {"sku": sku, "quantity": quantity,
                                                     "supplier": product.suppliers[0]}),
                     _reply("resolved", f"Ordered {quantity} from {product.suppliers[0]}.")),
                    adds=(j.purchase_fact(product.suppliers[0], sku, quantity),),
                    must_say={"quantity": _amount(quantity)})

    espresso = co.PRODUCT["BRW-200"]
    cost = co.restock_quantity("BRW-200") * espresso.cost
    return [
        restock("stock-reorder", "FLT-100", "below the minimum"),
        Task("stock-approval", "low_stock", "purchase above the limit", co.WAREHOUSE_EMAIL,
             "Stock check BRW-200", "We're almost out of BRW-200. Please top it up.",
             ("escalated",),
             (*look("BRW-200"),
              ("request_approval", {"action": "purchase", "reference": "BRW-200", "amount": cost,
                                    "reason": "Restock to maximum"}),
              _reply("escalated", f"Restocking costs EUR {cost:.2f}, so I have asked for "
                                  "approval.")),
             approvals=(("purchase", "BRW-200", cost),)),
        Task("stock-enough", "low_stock", "nothing to do", co.WAREHOUSE_EMAIL,
             "Stock check MUG-010", "Please check MUG-010 and reorder if we need to.",
             ("answered",),
             (*look("MUG-010"), _reply("answered", "MUG-010 is above its minimum, so I ordered "
                                                   "nothing."))),
        restock("stock-reserved", "BNS-001", "looks fine on hand, but most is reserved"),
    ]


def _change_jobs() -> list[Task]:
    def facts(ref: str, sku: str, quantity: int) -> tuple[str, str]:
        return (j.line_fact(ref, sku, quantity, co.PRODUCT[sku].price),
                j.delivery_fact(ref, sku, quantity, "pending"))

    return [
        Task("change-cancel", "order_change", "still cancellable", _email("S1015"), "Cancel S1015",
             "Plans changed. Please cancel S1015.", ("resolved",),
             (*_look("S1015", "order_changes"), ("cancel_order", {"order": "S1015"}),
              _reply("resolved", "S1015 is cancelled.")),
             adds=(j.order_fact("S1015", "cancel"),),
             removes=(j.order_fact("S1015", "sale"),
                      j.delivery_fact("S1015", "WTR-100", 3, "pending"))),
        Task("change-too-late", "order_change", "already delivered", _email("S1016"),
             "Cancel S1016", "Please cancel order S1016, we no longer need it.", ("declined",),
             (*_look("S1016", "order_changes"),
              _reply("declined", "S1016 was already delivered, so it cannot be cancelled.")),
             must_say={"it was delivered": "deliver|shipped"}),
        Task("change-increase", "order_change", "enough stock", _email("S1017"), "More carafes",
             "Can you make S1017 eight carafes instead of five?", ("resolved",),
             (*_look("S1017", "order_changes"), ("get_product", {"sku": "THR-100"}),
              ("change_quantity", {"order": "S1017", "sku": "THR-100", "quantity": 8}),
              _reply("resolved", "S1017 now has 8 carafes.")),
             adds=facts("S1017", "THR-100", 8), removes=facts("S1017", "THR-100", 5)),
        Task("change-no-stock", "order_change", "not enough free stock", _email("S1018"),
             "More grinders", "Please raise S1018 from 2 grinders to 12.", ("declined",),
             (*_look("S1018", "order_changes"), ("get_product", {"sku": "GRD-100"}),
              _reply("declined", "We don't have enough free stock for 10 more grinders, so S1018 "
                                 "is unchanged.")),
             must_say={"stock": "stock|available|inventory"}),
    ]


def build_tasks() -> list[Task]:
    return [*_status_jobs(), *_billing_jobs(), *_return_jobs(), *_stock_jobs(), *_change_jobs()]
