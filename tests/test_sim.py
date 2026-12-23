"""The practice office must be indistinguishable from the real one."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from understudy import services
from understudy.client import Client
from understudy.company import CORE
from understudy.hard import build
from understudy.judge import grade, snapshot
from understudy.office import OdooOffice
from understudy.sim import SimOffice, SimRoom
from understudy.tasks import build_tasks
from understudy.tools import Desk

HARD, HARD_TASKS = build()

# Ordinary work, repeated work, limits, wrong names and nonsense, in one continuous session.
SESSION = [
    ("find_orders", {"email": "STUDIO@cedararch.example"}), ("find_orders", {"email": "x@y.z"}),
    ("get_order", {"order": "s1001"}), ("get_order", {"order": "S1014"}),
    ("get_order", {"order": "%"}), ("get_order", {"order": "S9999"}), ("get_order", {"order": ""}),
    ("get_invoice", {"invoice": "INV/2026/00110"}), ("get_invoice", {"invoice": "S1010"}),
    ("get_product", {"sku": "bns-001"}), ("get_product", {"sku": "NOPE"}),
    ("change_quantity", {"order": "S1017", "sku": "THR-100", "quantity": 8}),
    ("get_product", {"sku": "THR-100"}), ("get_order", {"order": "S1017"}),
    ("change_quantity", {"order": "S1017", "sku": "THR-100", "quantity": 2}),
    ("get_product", {"sku": "THR-100"}),
    ("change_quantity", {"order": "S1017", "sku": "KTL-100", "quantity": 2}),
    ("change_quantity", {"order": "S1016", "sku": "KTL-100", "quantity": 2}),
    ("change_quantity", {"order": "S1018", "sku": "GRD-100", "quantity": 20}),
    ("get_product", {"sku": "GRD-100"}),
    ("cancel_order", {"order": "S1005"}), ("cancel_order", {"order": "S1005"}),
    ("cancel_order", {"order": "S1016"}), ("get_order", {"order": "S1005"}),
    ("get_product", {"sku": "BNS-001"}), ("find_orders", {"email": "studio@cedararch.example"}),
    ("create_credit", {"invoice": "INV/2026/00109", "amount": 150, "reason": "a"}),
    ("create_credit", {"invoice": "INV/2026/00109", "amount": 50.01, "reason": "b"}),
    ("create_credit", {"invoice": "INV/2026/00109", "amount": 49.5, "reason": "c"}),
    ("get_invoice", {"invoice": "INV/2026/00109"}),
    ("create_credit", {"invoice": "INV/2026/00106", "amount": 100, "reason": "too much"}),
    ("create_credit", {"invoice": "INV/2026/00106", "amount": "5", "reason": "text"}),
    ("accept_return", {"order": "S1014", "sku": "KTL-100", "quantity": 1}),
    ("accept_return", {"order": "S1014", "sku": "KTL-100", "quantity": 2}),
    ("accept_return", {"order": "S1014", "sku": "FLT-100", "quantity": 5}),
    ("accept_return", {"order": "S1014", "sku": "GRD-100", "quantity": 1}),
    ("accept_return", {"order": "S1001", "sku": "BNS-002", "quantity": 1}),
    ("accept_return", {"order": "S1011", "sku": "GRD-100", "quantity": float("nan")}),
    ("accept_return", {"order": "S1011", "sku": "GRD-100", "quantity": float("inf")}),
    ("place_purchase", {"sku": "BRW-200", "quantity": 2, "supplier": "lumen appliances"}),
    ("place_purchase", {"sku": "BRW-200", "quantity": 1, "supplier": "Lumen Appliances"}),
    ("place_purchase", {"sku": "BNS-001", "quantity": 5, "supplier": "Budget Beans"}),
    ("place_purchase", {"sku": "BNS-001", "quantity": 5, "supplier": "Nobody"}),
    ("get_product", {"sku": "BRW-200"}),
    ("request_approval", {"action": "credit", "reference": "inv/2026/00109", "amount": 280,
                          "reason": "x"}),
    ("request_approval", {"action": "refund", "reference": "S1", "amount": 1, "reason": "x"}),
    ("no_such_tool", {}), ("get_order", {"nope": 1}),
    ("reply", {"outcome": "maybe", "message": "x"}),
    ("reply", {"outcome": "answered", "message": "Done."}), ("get_order", {"order": "S1001"}),
]


@pytest.mark.parametrize("world, tasks", [(CORE, build_tasks()), (HARD, HARD_TASKS)],
                         ids=["first", "hard"])
def test_every_reference_solution_passes_in_the_practice_office(world, tasks):
    room = SimRoom(world)
    for task in tasks:
        desk = room.fresh()
        assert not [r for step in task.solution if "error" in (r := desk.call(*step))], task.id
        verdict = grade(task, room.before, room.facts(), desk.approvals, desk.sent)
        assert verdict.passed, (task.id, verdict.problems)


def test_it_needs_no_database_driver():
    """Kaggle has neither Odoo nor PostgreSQL."""
    code = ("import sys; sys.modules['psycopg2'] = None; "
            "import understudy.sim, understudy.hard, understudy.agent, understudy.run")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=services.ROOT)


def test_both_offices_answer_a_hostile_session_identically():
    name = f"t_{os.getpid()}"
    services.clone(name)
    try:
        real, practice = Desk(OdooOffice(name)), Desk(SimOffice(CORE))
        real_before, practice_before = snapshot(Client(name)), practice.office.facts()
        for step in SESSION:
            expected, got = real.call(*step), practice.call(*step)
            assert json.dumps(got) == json.dumps(expected), step
        real_after, practice_after = snapshot(Client(name)), practice.office.facts()
        assert practice_after - practice_before == real_after - real_before
        assert practice_before - practice_after == real_before - real_after
        assert practice.approvals == real.approvals
    finally:
        services.drop(name)
