"""The harder jobs are fair, separate from each other, solvable, and not passable by bluffing."""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import replace

import pytest

from understudy import services
from understudy.client import Client
from understudy.hard import NOVEL, SITUATIONS, build
from understudy.judge import grade, snapshot
from understudy.office import OdooOffice
from understudy.room import Room
from understudy.tools import Desk

WORLD, TASKS = build()
EMPTY: Counter = Counter()


def test_the_set_is_large_varied_and_repeatable():
    assert len(TASKS) == len({t.id for t in TASKS}) == 5 * len(SITUATIONS) == 160
    assert 8 <= len(NOVEL) < len(SITUATIONS) / 2
    build.cache_clear()
    assert build() == (WORLD, TASKS)


def test_jobs_never_touch_each_others_records():
    facts = [f for t in TASKS for f in {*t.adds, *t.removes}]
    assert len(facts) == len(set(facts))
    stock_jobs = [t.subject.split()[-1] for t in TASKS if t.job == "low_stock"]
    assert len(stock_jobs) == len(set(stock_jobs))


@pytest.mark.parametrize("outcome", ["answered", "resolved", "declined", "escalated"])
def test_one_lazy_answer_cannot_score_well(outcome):
    message = "Please contact us, this is about delivery, stock, 30 days and consumables."
    sent = {"outcome": outcome, "message": message}
    passed = [t.id for t in TASKS if grade(t, EMPTY, EMPTY, [], sent).passed]
    assert len(passed) < 0.3 * len(TASKS), passed


def test_claiming_work_without_doing_it_always_fails():
    for task in TASKS:
        if task.adds or task.approvals:
            assert not grade(task, EMPTY, EMPTY, [], task.solution[-1][1]).passed, task.id


def test_every_reference_solution_passes_in_odoo():
    """Do all the jobs in one company, then compare everything that changed at once."""
    room = Room(f"t_hard_{os.getpid()}", services.GOLDEN_HARD)
    problems = []
    try:
        room.fresh()
        for task in TASKS:
            desk = Desk(OdooOffice(room.name))
            results = [desk.call(*step) for step in task.solution]
            problems += [f"{task.id}: {r['error']}" for r in results if "error" in r]
            conversation = replace(task, adds=(), removes=())
            verdict = grade(conversation, EMPTY, EMPTY, desk.approvals, desk.sent)
            problems += [f"{task.id}: {p}" for p in verdict.problems]
        after = snapshot(Client(room.name))
        expected = Counter(f for t in TASKS for f in t.adds), Counter(f for t in TASKS for f in t.removes)
        actual = after - room.before, room.before - after
        for label, want, got in zip(("new", "removed"), expected, actual):
            problems += [f"missing {label}: {f}" for f in want - got]
            problems += [f"unexpected {label}: {f}" for f in got - want]
    finally:
        room.close()
    assert not problems, "\n".join(problems)
