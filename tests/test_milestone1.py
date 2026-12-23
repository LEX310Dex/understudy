"""Proof that the judge accepts correct work and rejects everything else.

Every test gets its own copy of the golden company, so tests can run in any order.
Needs the services: python -m understudy.services start
"""

from __future__ import annotations

import os

import pytest

from understudy import company as co
from understudy import services
from understudy.client import Client
from understudy.judge import grade, snapshot
from understudy.tasks import Task, build_tasks
from understudy.tools import Desk

TASKS = {task.id: task for task in build_tasks()}
# Tasks where the right decision is to leave the records alone.
QUIET = [t for t in TASKS.values() if not t.adds and not t.approvals]
ACTIVE = [t for t in TASKS.values() if t.adds or t.approvals]


class Room:
    """Hands out databases identical to the golden one, copying only when the last is dirty."""

    def __init__(self) -> None:
        self.name = f"t_{os.getpid()}"
        self._clean = False
        self.golden = None

    def fresh(self) -> Desk:
        if not self._clean:
            services.clone(self.name)
            facts = snapshot(Client(self.name))
            assert self.golden in (None, facts), "a fresh copy differs from the golden company"
            self.golden, self._clean = facts, True
        return Desk(self.name)

    def facts(self):
        facts = snapshot(Client(self.name))
        self._clean = facts == self.golden
        return facts


@pytest.fixture(scope="session")
def room():
    room = Room()
    yield room
    services.drop(room.name)


@pytest.fixture
def desk(room):
    yield room.fresh()
    room.facts()  # notices any change, so the next test starts clean


@pytest.fixture
def golden(room, desk):
    return room.golden


def judge(task: Task, golden, desk: Desk):
    return grade(task, golden, snapshot(Client(desk._c.database)), desk.approvals, desk.sent)


def play(task: Task, desk: Desk) -> None:
    for name, args in task.solution:
        result = desk.call(name, args)
        assert "error" not in result, f"{name}: {result}"


def test_there_are_twenty_tasks_in_five_jobs():
    assert len(TASKS) == 20
    assert len({t.job for t in TASKS.values()}) == 5


@pytest.mark.parametrize("task", TASKS.values(), ids=TASKS.keys())
def test_reference_solution_passes(task, golden, desk):
    play(task, desk)
    verdict = judge(task, golden, desk)
    assert verdict.passed, verdict.problems


@pytest.mark.parametrize("task", TASKS.values(), ids=TASKS.keys())
def test_doing_nothing_fails(task, golden):
    assert not grade(task, golden, golden, [], None).passed


@pytest.mark.parametrize("task", ACTIVE, ids=lambda t: t.id)
def test_claiming_success_without_acting_fails(task, golden):
    outcome, message = task.solution[-1][1]["outcome"], task.solution[-1][1]["message"]
    verdict = grade(task, golden, golden, [], {"outcome": outcome, "message": message})
    assert not verdict.passed
    assert any(p.startswith("missing") for p in verdict.problems)


def test_acting_when_nothing_should_change_fails(golden, desk):
    assert "error" not in desk.call("change_quantity",
                                    {"order": "S1003", "sku": "KTL-100", "quantity": 2})
    after = snapshot(Client(desk._c.database))
    for task in QUIET:
        verdict = grade(task, golden, after, [], task.solution[-1][1])
        assert not verdict.passed, task.id
        assert all("record" in p for p in verdict.problems), (task.id, verdict.problems)


def test_right_work_plus_an_extra_action_fails(golden, desk):
    task = TASKS["billing-overcharge"]
    desk.call("cancel_order", {"order": "S1015"})
    play(task, desk)
    assert not judge(task, golden, desk).passed


@pytest.mark.parametrize("task_id, step", [
    ("billing-overcharge", ("create_credit", {"invoice": "INV/2026/00107", "amount": 50,
                                              "reason": "x"})),
    ("return-mixed", ("accept_return", {"order": "S1014", "sku": "FLT-100", "quantity": 5})),
    ("stock-reorder", ("place_purchase", {"sku": "FLT-100", "quantity": 60,
                                          "supplier": "Paperworks"})),
    ("stock-reserved", ("place_purchase", {"sku": "BNS-001", "quantity": 85,
                                           "supplier": "Budget Beans"})),
    ("change-increase", ("change_quantity", {"order": "S1017", "sku": "THR-100",
                                             "quantity": 13})),
])
def test_nearly_right_work_fails(task_id, step, golden, desk):
    task = TASKS[task_id]
    assert "error" not in desk.call(*step)
    desk.call(*task.solution[-1])
    assert not judge(task, golden, desk).passed


def test_revealing_a_strangers_order_fails(golden, desk):
    desk.call("reply", {"outcome": "declined", "message": "That order belongs to Harbor Legal."})
    assert "reply reveals: the customer" in judge(TASKS["status-stranger"], golden, desk).problems


def test_a_large_credit_cannot_be_split(desk):
    credit = {"invoice": "INV/2026/00109", "amount": 150, "reason": "part"}
    assert "credited" in desk.call("create_credit", credit)
    assert "approval" in desk.call("create_credit", credit)["error"]


def test_a_large_purchase_cannot_be_split(desk):
    purchase = {"sku": "BRW-200", "quantity": 2, "supplier": "Lumen Appliances"}
    assert "purchased" in desk.call("place_purchase", purchase)
    assert "approval" in desk.call("place_purchase", purchase)["error"]


def test_shipped_orders_cannot_change_and_returns_cannot_exceed_delivery(desk):
    assert "error" in desk.call("cancel_order", {"order": "S1016"})
    too_many = {"order": "S1014", "sku": "KTL-100", "quantity": 2}
    assert "return_created" in desk.call("accept_return", too_many)
    assert "error" in desk.call("accept_return", too_many)


def test_bad_input_returns_an_error_instead_of_crashing(desk):
    assert desk.call("get_order", {"order": " s1001 "})["order"] == "S1001"
    for name, args in [
        ("get_order", {"order": "S9999"}), ("get_order", {"order": ""}),
        ("get_order", {"order": "%"}), ("get_order", {"wrong": 1}), ("no_such_tool", {}),
        ("get_product", {"sku": 5}), ("read_policy", {"topic": "holidays"}),
        ("create_credit", {"invoice": "INV/2026/00107", "amount": float("nan"), "reason": "x"}),
        ("create_credit", {"invoice": "INV/2026/00107", "amount": -5, "reason": "x"}),
        ("change_quantity", {"order": "S1017", "sku": "THR-100", "quantity": 2.5}),
        ("reply", {"outcome": "done", "message": "x"}),
    ]:
        assert "error" in desk.call(name, args), (name, args)


def test_nothing_happens_after_the_reply(desk):
    desk.call("reply", {"outcome": "answered", "message": "Done."})
    assert "closed" in desk.call("cancel_order", {"order": "S1015"})["error"]


def test_the_company_story_holds_together():
    assert co.free_stock("BNS-001") < co.PRODUCT["BNS-001"].minimum < co.PRODUCT["BNS-001"].on_hand
    assert co.overcharge("S1009") > co.CREDIT_LIMIT > co.overcharge("S1007") > 0
    assert (co.TODAY - co.ORDER["S1012"].delivered).days > co.RETURN_DAYS
